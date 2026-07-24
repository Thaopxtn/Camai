import uuid

from app.security import create_access_token, decode_access_token, hash_password, verify_password


def test_password_hash_is_not_plaintext() -> None:
    encoded = hash_password("correct-horse-battery-staple")
    assert encoded != "correct-horse-battery-staple"
    assert verify_password("correct-horse-battery-staple", encoded)
    assert not verify_password("wrong-password", encoded)


def test_access_token_round_trip() -> None:
    user_id = uuid.uuid4()
    token, expires = create_access_token(user_id)
    assert expires.tzinfo is not None
    assert decode_access_token(token) == user_id
