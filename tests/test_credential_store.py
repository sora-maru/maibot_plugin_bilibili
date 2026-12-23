import base64
import json

import pytest

from maibot_plugin_bilibili.bili_client import BiliClient
from maibot_plugin_bilibili.core.credential_store import CredentialStore
from maibot_plugin_bilibili.core.data_manager import DataManager
from maibot_plugin_bilibili.core.models import SubscriptionRecord


async def test_migrates_plaintext_preserves_subscriptions_and_clear(tmp_path):
    credential = {"sessdata": "secret-cookie", "bili_jct": "csrf"}
    path = tmp_path / "subscriptions.json"
    path.write_text(json.dumps({"credential": credential, "bili_sub_list": {"chat": [{"uid": 42, "last": "123"}]}}), encoding="utf-8")
    store = DataManager(tmp_path)
    assert store.get_credential() == credential
    assert "credential" not in json.loads(path.read_text(encoding="utf-8"))
    assert store.get_subscription("chat", 42).last == "123"
    assert b"secret-cookie" not in (tmp_path / "credential.bin").read_bytes()
    assert len((tmp_path / "credential.key").read_bytes()) == 32
    await store.set_credential({"sessdata": "new-secret"})
    assert DataManager(tmp_path).get_credential() == {"sessdata": "new-secret"}
    await store.clear_credential()
    assert not (tmp_path / "credential.bin").exists()
    assert store.get_credential() is None


def test_env_key_and_invalid_key(tmp_path, monkeypatch):
    monkeypatch.setenv("BILI_MASTER_KEY", base64.b64encode(bytes(range(32))).decode())
    store = CredentialStore(tmp_path)
    store.save({"sessdata": "secret"})
    assert store.load() == {"sessdata": "secret"}
    assert not store.key_path.exists()
    monkeypatch.setenv("BILI_MASTER_KEY", "invalid-key")
    with pytest.raises(ValueError):
        store.load()


def test_missing_key_does_not_overwrite_ciphertext(tmp_path):
    store = CredentialStore(tmp_path)
    store.save({"sessdata": "secret"})
    previous = store.credential_path.read_bytes()
    store.key_path.unlink()
    with pytest.raises(ValueError):
        store.load()
    assert store.credential_path.read_bytes() == previous and not store.key_path.exists()


def test_legacy_record_roundtrip():
    record = SubscriptionRecord.from_dict({"uid": "42"})
    assert record.up_name == ""
    record.up_name = "昵称"
    assert SubscriptionRecord.from_dict(record.to_dict()).up_name == "昵称"
    assert SubscriptionRecord(42, "cursor").last == "cursor"


@pytest.mark.parametrize("code", [412, -352, -412, -101])
def test_risk_error_identification(code):
    client = BiliClient()
    assert client.record_request_error(RuntimeError({"code": code}))
    assert client.risk_count == 1
    client.mark_request_success()
    assert client.risk_count == 0
    assert not client.record_request_error(RuntimeError("unrelated failure"))
