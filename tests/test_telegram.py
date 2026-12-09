from datetime import UTC, datetime

from gym_booking.telegram import FakeTelegramTransport, create_link_token, hash_chat_id


def test_link_tokens_are_single_use_material_and_chat_ids_are_hashed() -> None:
    token = create_link_token()
    assert token.raw
    assert token.digest != token.raw
    assert token.expires_at > datetime.now(UTC)
    assert hash_chat_id("123") != "123"


def test_fake_transport_collects_messages_without_network() -> None:
    transport = FakeTelegramTransport()
    transport.send_message("123", "booking confirmed")
    assert transport.messages == [("123", "booking confirmed")]
