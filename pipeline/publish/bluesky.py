"""Bluesky publisher via AT Protocol.

Auth: app password -> session JWT. Posts via com.atproto.repo.createRecord.
Supports text-only, text+image, and three composable extras:
  quote={"uri", "cid"}                 embeds that post (a quote post)
  reply_to={"root": ref, "parent": ref}  threads under an existing post
  link={"text", "url"}                 appends a clickable link after the text
The result carries `ref`, the new post's own strong ref, so a caller can
thread the next post onto it.
Rate limit: ~1,666 creates/hr (5,000 pts/hr at 3 pts per create).
Bot policy: label account as automated, no unsolicited interactions.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from atproto import Client, client_utils, models

from pipeline.config import Config
from pipeline.publish import PostResult


def quote_embed(quote: dict) -> models.AppBskyEmbedRecord.Main:
    """Strong ref (uri + cid) -> the record embed that renders as a quote post.

    Both fields are required: the cid pins the exact version quoted, and the
    AppView rejects a record embed without it.
    """
    return models.AppBskyEmbedRecord.Main(record=_strong_ref(quote, "quote"))


def _strong_ref(ref: dict, what: str) -> models.ComAtprotoRepoStrongRef.Main:
    uri, cid = (ref or {}).get("uri"), (ref or {}).get("cid")
    if not (uri and cid) or not uri.startswith("at://"):
        raise ValueError(f"{what} needs an at:// uri and a cid")
    return models.ComAtprotoRepoStrongRef.Main(uri=uri, cid=cid)


def reply_ref(reply_to: dict) -> models.AppBskyFeedPost.ReplyRef:
    """{"root", "parent"} strong refs -> the reply pointer of a threaded post."""
    return models.AppBskyFeedPost.ReplyRef(
        root=_strong_ref((reply_to or {}).get("root"), "reply_to.root"),
        parent=_strong_ref((reply_to or {}).get("parent"), "reply_to.parent"))


def with_link(draft: str, link: dict) -> client_utils.TextBuilder:
    """The draft, then the link text as a clickable link. A link facet notifies
    nobody; a mention facet would."""
    text, url = (link or {}).get("text"), (link or {}).get("url")
    if not (text and url) or not url.startswith("https://"):
        raise ValueError("link needs text and an https:// url")
    return client_utils.TextBuilder().text(draft).link(text, url)


@dataclass
class BlueskyPublisher:
    channel: str = "bluesky"

    def publish(
        self,
        draft: str,
        config: Config,
        image_url: str | None = None,
        image_alt: str | None = None,
        quote: dict | None = None,
        reply_to: dict | None = None,
        link: dict | None = None,
        **kwargs,
    ) -> PostResult:
        creds = config.require_bluesky()

        # A quote and an image together need recordWithMedia, which nothing
        # sends yet. Refuse rather than silently drop one of them.
        if quote and image_url:
            return PostResult(url=None, channel=self.channel, success=False,
                              error="quote + image is not supported")
        # Build every extra before logging in: a malformed record fails here,
        # not halfway through a thread.
        embed = reply = None
        text: str | client_utils.TextBuilder = draft
        try:
            if quote:
                embed = quote_embed(quote)
            if reply_to:
                reply = reply_ref(reply_to)
            if link:
                text = with_link(draft, link)
        except ValueError as e:
            return PostResult(url=None, channel=self.channel, success=False, error=str(e))

        if config.dry_run:
            img_note = " + image" if image_url else ""
            quote_note = f" quoting {quote['uri']}" if quote else ""
            reply_note = f" replying to {reply_to['parent']['uri']}" if reply_to else ""
            return PostResult(
                url=None,
                channel=self.channel,
                success=True,
                error=f"[dry run] would post to Bluesky{img_note}{quote_note}{reply_note}",
            )

        try:
            client = Client()
            client.login(creds.handle, creds.app_password)

            if image_url:
                # Download image (follow redirects), upload as blob, fix mime type
                img_resp = httpx.get(image_url, timeout=15, follow_redirects=True)
                img_data = img_resp.content
                content_type = img_resp.headers.get("content-type", "image/png")
                if ";" in content_type:
                    content_type = content_type.split(";")[0].strip()
                if not content_type.startswith("image/"):
                    content_type = "image/png"

                upload = client.upload_blob(img_data)
                upload.blob.mime_type = content_type  # SDK doesn't set this correctly

                images = [{"alt": image_alt or "", "image": upload.blob}]
                embed = {"$type": "app.bsky.embed.images", "images": images}

            response = client.send_post(text=text, embed=embed, reply_to=reply)

            uri = response.uri
            rkey = uri.split("/")[-1]
            url = f"https://bsky.app/profile/{creds.handle}/post/{rkey}"

            return PostResult(url=url, channel=self.channel, success=True,
                              ref={"uri": uri, "cid": getattr(response, "cid", None)})

        except Exception as e:
            return PostResult(
                url=None,
                channel=self.channel,
                success=False,
                error=str(e),
            )
