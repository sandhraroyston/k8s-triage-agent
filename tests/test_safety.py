from agent.safety import clip, looks_secret, redact


def test_redacts_secret_key_value():
    assert "hunter2" not in redact("DB_PASSWORD=hunter2")
    assert "abc123" not in redact("api_key: abc123")


def test_redacts_bearer_token():
    out = redact("Authorization: Bearer abc.def.ghi")
    assert "abc.def.ghi" not in out
    assert "Bearer <redacted>" in out


def test_redacts_password_in_url_but_keeps_user_and_host():
    out = redact("connecting to postgresql://triage:s3cret@db:5432/app")
    assert "s3cret" not in out
    assert "triage" in out and "db:5432" in out


def test_leaves_normal_error_messages_alone():
    msg = "KeyError: 'DATABASE_URL'"
    assert redact(msg) == msg


def test_looks_secret():
    assert looks_secret("STRIPE_API_KEY")
    assert not looks_secret("LOG_LEVEL")


def test_clip_keeps_tail_for_logs():
    out = clip("0123456789", limit=4, keep="tail")
    assert out.endswith("6789")
    assert "truncated 6" in out


def test_clip_leaves_short_text_alone():
    assert clip("short", limit=100) == "short"