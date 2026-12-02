"""Publisher tests — verify dry-run behavior and interface compliance."""

from __future__ import annotations

import pytest

from pipeline.config import BlueskyConfig, Config, DevtoConfig, HashnodeConfig, MastodonConfig
from pipeline.publish import get_publisher
from pipeline.publish.bluesky import BlueskyPublisher
from pipeline.publish.devto import DevtoPublisher
from pipeline.publish.hashnode import HashnodePublisher
from pipeline.publish.mastodon import MastodonPublisher


def _dry_config() -> Config:
    """Config with all creds present but dry_run=True."""
    return Config(
        anthropic_api_key="sk-test",
        bluesky=BlueskyConfig(handle="test.bsky.social", app_password="pw"),
        devto=DevtoConfig(api_key="devto-key"),
        hashnode=HashnodeConfig(pat="hn-pat", publication_id="pub-123"),
        mastodon=MastodonConfig(access_token="masto-tok", instance_url="https://mastodon.social"),
        dry_run=True,
    )


def test_bluesky_dry_run() -> None:
    publisher = BlueskyPublisher()
    result = publisher.publish("test draft", _dry_config())
    assert result.success
    assert result.channel == "bluesky"
    assert "dry run" in result.error


def test_devto_dry_run() -> None:
    publisher = DevtoPublisher()
    result = publisher.publish("test draft", _dry_config())
    assert result.success
    assert result.channel == "devto"
    assert "dry run" in result.error


def test_hashnode_dry_run() -> None:
    publisher = HashnodePublisher()
    result = publisher.publish("test draft", _dry_config())
    assert result.success
    assert result.channel == "hashnode"
    assert "dry run" in result.error


def test_mastodon_dry_run() -> None:
    publisher = MastodonPublisher()
    result = publisher.publish("test draft", _dry_config())
    assert result.success
    assert result.channel == "mastodon"
    assert "dry run" in result.error


def test_get_publisher_returns_correct_types() -> None:
    # get_publisher wraps each publisher (_Destyled — em-dash strip at the
    # publish boundary), so assert the routed channel, not the wrapper type.
    assert get_publisher("bluesky").channel == "bluesky"
    assert get_publisher("devto").channel == "devto"
    assert get_publisher("hashnode").channel == "hashnode"
    assert get_publisher("mastodon").channel == "mastodon"


def test_get_publisher_case_insensitive() -> None:
    assert get_publisher("Bluesky").channel == "bluesky"
    assert get_publisher("DEVTO").channel == "devto"


def test_destyle_strips_emdashes_but_keeps_ranges() -> None:
    from pipeline.publish import destyle
    assert destyle("a free upgrade — it never came") == "a free upgrade, it never came"
    assert destyle("word—word") == "word, word"
    assert destyle("range $3–5k stays") == "range $3–5k stays"  # en-dash untouched
    assert destyle("plain, comma text") == "plain, comma text"
    assert destyle(None) is None


def test_get_publisher_unknown_raises() -> None:
    with pytest.raises(ValueError, match="No publisher for channel"):
        get_publisher("twitter")


def test_all_publishers_have_channel_attr() -> None:
    for name in ["bluesky", "devto", "hashnode", "mastodon"]:
        pub = get_publisher(name)
        assert pub.channel == name


def test_bluesky_missing_creds_raises() -> None:
    config = Config(dry_run=False)
    publisher = BlueskyPublisher()
    # Should raise ConfigError, not crash with AttributeError
    from pipeline.config import ConfigError
    with pytest.raises(ConfigError):
        publisher.publish("test", config)


def test_mastodon_missing_creds_raises() -> None:
    config = Config(dry_run=False)
    publisher = MastodonPublisher()
    from pipeline.config import ConfigError
    with pytest.raises(ConfigError):
        publisher.publish("test", config)


# --- quote posts -----------------------------------------------------------

QUOTE = {"uri": "at://did:plc:abc123/app.bsky.feed.post/3kxyz", "cid": "bafyreiabc"}


def test_bluesky_quote_dry_run_names_the_quoted_post() -> None:
    result = BlueskyPublisher().publish("a take", _dry_config(), quote=QUOTE)
    assert result.success
    assert QUOTE["uri"] in (result.error or "")


def test_bluesky_quote_sends_a_record_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live path: the quote reaches send_post as an embed.record strong ref."""
    from pipeline.publish import bluesky as mod

    sent: dict = {}

    class FakeClient:
        def login(self, handle: str, pw: str) -> None:
            sent["login"] = handle

        def send_post(self, text: str, embed=None, reply_to=None):  # noqa: ANN001
            sent["text"], sent["embed"], sent["reply_to"] = text, embed, reply_to

            class R:
                uri = "at://did:plc:me/app.bsky.feed.post/3knew"

            return R()

    monkeypatch.setattr(mod, "Client", FakeClient)
    config = _dry_config()
    config.dry_run = False
    result = BlueskyPublisher().publish("a take", config, quote=QUOTE)

    assert result.success and result.url.endswith("/post/3knew")
    assert sent["text"] == "a take" and sent["reply_to"] is None
    wire = sent["embed"].model_dump(by_alias=True, exclude_none=True)
    assert wire["$type"] == "app.bsky.embed.record"
    assert wire["record"]["uri"] == QUOTE["uri"]
    assert wire["record"]["cid"] == QUOTE["cid"]


def test_bluesky_quote_without_cid_fails_before_login() -> None:
    result = BlueskyPublisher().publish("a take", _dry_config(), quote={"uri": QUOTE["uri"]})
    assert not result.success
    assert "cid" in (result.error or "")


def test_bluesky_quote_with_image_is_refused() -> None:
    result = BlueskyPublisher().publish(
        "a take", _dry_config(), quote=QUOTE, image_url="https://example.com/a.png")
    assert not result.success


REF = {"uri": "at://did:plc:me/app.bsky.feed.post/3khead", "cid": "bafyhead"}


def test_bluesky_reply_and_link_reach_send_post(monkeypatch: pytest.MonkeyPatch) -> None:
    from pipeline.publish import bluesky as mod

    sent: dict = {}

    class FakeClient:
        def login(self, handle: str, pw: str) -> None:
            pass

        def send_post(self, text, embed=None, reply_to=None):  # noqa: ANN001
            sent.update(text=text, embed=embed, reply_to=reply_to)

            class R:
                uri = "at://did:plc:me/app.bsky.feed.post/3kcredit"
                cid = "bafycredit"

            return R()

    monkeypatch.setattr(mod, "Client", FakeClient)
    config = _dry_config()
    config.dry_run = False
    result = BlueskyPublisher().publish(
        "Words by someone: ", config, reply_to={"root": REF, "parent": REF},
        link={"text": "their reply", "url": "https://bsky.app/profile/x/post/1"})

    assert result.success
    assert result.ref == {"uri": "at://did:plc:me/app.bsky.feed.post/3kcredit",
                          "cid": "bafycredit"}
    assert sent["embed"] is None
    wire = sent["reply_to"].model_dump(by_alias=True, exclude_none=True)
    assert wire["root"]["uri"] == REF["uri"] and wire["parent"]["cid"] == REF["cid"]
    assert sent["text"].build_text() == "Words by someone: their reply"
    [facet] = sent["text"].build_facets()
    feature = facet.model_dump(by_alias=True, exclude_none=True)["features"][0]
    assert feature == {"uri": "https://bsky.app/profile/x/post/1",
                       "$type": "app.bsky.richtext.facet#link"}


def test_bluesky_malformed_reply_or_link_fails_before_login() -> None:
    bad_reply = BlueskyPublisher().publish("x", _dry_config(), reply_to={"root": REF})
    assert not bad_reply.success and "parent" in (bad_reply.error or "")
    bad_link = BlueskyPublisher().publish("x", _dry_config(), link={"text": "t", "url": "ftp://a"})
    assert not bad_link.success


def _run_queue(tmp_path, monkeypatch, record: dict, results: list):
    """Run postapproved over one record with a scripted fake publisher."""
    import json

    from pipeline import postapproved

    queue = tmp_path / "pre-approved"
    queue.mkdir()
    (queue / f"{record['id']}.json").write_text(json.dumps(record))
    calls: list[dict] = []
    manifest: list[dict] = []
    script = iter(results)

    class FakePub:
        channel = "bluesky"

        def publish(self, draft, config, **kwargs):  # noqa: ANN001
            calls.append({"draft": draft, **kwargs})
            return next(script)

    monkeypatch.setattr(postapproved, "PREAPPROVED", queue)
    monkeypatch.setattr(postapproved, "DONE", queue / "posted")
    monkeypatch.setattr(postapproved, "get_publisher", lambda ch: FakePub())
    monkeypatch.setattr(postapproved, "add_to_manifest", lambda **kw: manifest.append(kw))
    postapproved.run(_dry_config())
    return calls, manifest, queue


ECHO_RECORD = {
    "id": "echo-2099-01-01", "date": "2099-01-01", "project": "echo",
    "angle": "echo:2099-01-01:mcp", "requires": ["quote", "thread", "link"],
    "posts": [
        {"channel": "bluesky", "text": "a take", "quote": QUOTE},
        {"channel": "bluesky", "text": "The words above are x's: ", "reply_to": "previous",
         "link": {"text": "their reply", "url": "https://bsky.app/profile/x/post/1"}},
    ],
}


def test_postapproved_posts_the_quote_then_threads_the_credit(tmp_path, monkeypatch) -> None:
    from pipeline.publish import PostResult

    head = PostResult(url="https://bsky.app/profile/us/post/3khead", channel="bluesky",
                      success=True, ref=REF)
    credit = PostResult(url="https://bsky.app/profile/us/post/3kcredit", channel="bluesky",
                        success=True, ref={"uri": "at://x/y/z", "cid": "c"})
    calls, manifest, queue = _run_queue(tmp_path, monkeypatch, ECHO_RECORD, [head, credit])

    assert calls[0] == {"draft": "a take", "quote": QUOTE}
    assert calls[1]["reply_to"] == {"root": REF, "parent": REF}
    assert calls[1]["link"]["url"] == "https://bsky.app/profile/x/post/1"
    # one manifest row: the thread's head, under its own project
    assert [(m["project"], m["url"]) for m in manifest] == [
        ("echo", "https://bsky.app/profile/us/post/3khead")]
    assert (queue / "posted" / "echo-2099-01-01.json").exists()


def test_a_credit_never_posts_alone_when_the_quote_failed(tmp_path, monkeypatch) -> None:
    from pipeline.publish import PostResult

    failed = PostResult(url=None, channel="bluesky", success=False, error="boom")
    calls, manifest, _ = _run_queue(tmp_path, monkeypatch, ECHO_RECORD, [failed])

    assert len(calls) == 1 and manifest == []


def test_a_record_needing_an_unknown_capability_stays_queued(tmp_path, monkeypatch) -> None:
    record = {**ECHO_RECORD, "requires": ["quote", "video"]}
    calls, manifest, queue = _run_queue(tmp_path, monkeypatch, record, [])

    assert calls == [] and manifest == []
    assert (queue / "echo-2099-01-01.json").exists()
    assert not (queue / "posted" / "echo-2099-01-01.json").exists()


def test_plain_records_publish_exactly_as_before(tmp_path, monkeypatch) -> None:
    """The research lane's record shape: no extras reach the publisher."""
    from pipeline.publish import PostResult

    record = {"id": "research-2099-01-01-1", "date": "2099-01-01", "project": "research",
              "angle": "angle:x", "posts": [{"channel": "bluesky", "text": "a finding"}]}
    ok = PostResult(url="https://bsky.app/profile/us/post/1", channel="bluesky", success=True)
    calls, manifest, _ = _run_queue(tmp_path, monkeypatch, record, [ok])

    assert calls == [{"draft": "a finding"}]
    assert manifest[0]["project"] == "research" and manifest[0]["angle"] == "angle:x"


def test_a_paced_batch_goes_out_a_few_per_run(tmp_path, monkeypatch) -> None:
    """Five paced echo records and two research records: each run sends two
    echo records in id order and leaves the rest; research is never held back."""
    import json

    from pipeline import postapproved
    from pipeline.publish import PostResult

    queue = tmp_path / "pre-approved"
    queue.mkdir()
    for n in range(1, 6):
        rec = {"id": f"echo-2099-01-01-{n:02d}", "project": "echo", "per_run": 2,
               "requires": ["quote", "pace"], "angle": f"echo:{n}",
               "posts": [{"channel": "bluesky", "text": f"take {n}", "quote": QUOTE}]}
        (queue / f"{rec['id']}.json").write_text(json.dumps(rec))
    for n in (1, 2):
        rec = {"id": f"research-2099-01-01-{n}", "project": "research", "angle": "a",
               "posts": [{"channel": "bluesky", "text": f"finding {n}"}]}
        (queue / f"{rec['id']}.json").write_text(json.dumps(rec))
    calls: list[str] = []

    class FakePub:
        channel = "bluesky"

        def publish(self, draft, config, **kwargs):  # noqa: ANN001
            calls.append(draft)
            return PostResult(url="https://bsky.app/profile/us/post/1", channel="bluesky",
                              success=True, ref=REF)

    monkeypatch.setattr(postapproved, "PREAPPROVED", queue)
    monkeypatch.setattr(postapproved, "DONE", queue / "posted")
    monkeypatch.setattr(postapproved, "get_publisher", lambda ch: FakePub())
    monkeypatch.setattr(postapproved, "add_to_manifest", lambda **kw: None)

    def waiting() -> list[str]:
        return sorted(p.stem for p in queue.glob("*.json"))

    postapproved.run(_dry_config())
    assert calls == ["take 1", "take 2", "finding 1", "finding 2"]
    assert waiting() == ["echo-2099-01-01-03", "echo-2099-01-01-04", "echo-2099-01-01-05"]
    postapproved.run(_dry_config())
    assert calls[4:] == ["take 3", "take 4"] and waiting() == ["echo-2099-01-01-05"]
    postapproved.run(_dry_config())
    assert calls[6:] == ["take 5"] and waiting() == []
