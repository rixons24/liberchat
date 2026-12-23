from pydantic_settings import BaseSettings

DEFAULT_JWT_SECRET = "dev-only-change-me"
DEFAULT_CONTACT_SALT = "dev-only-change-me-too"


class Settings(BaseSettings):
    # The app and Alembic both connect with SYNC_DATABASE_URL.
    sync_database_url: str = "postgresql://liberchat:liberchat@localhost:5432/liberchat"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7
    contact_ref_salt: str = DEFAULT_CONTACT_SALT

    # Browser origins allowed to call the API, comma separated.
    cors_origins: str = (
        "https://liberchat-3e9j.onrender.com,"
        "http://localhost:8080,http://127.0.0.1:8080"
    )

    # Media stays off until uploads can really be scanned. Turning this on
    # is not enough by itself: scan_client.is_ready() must also be true.
    media_uploads_enabled: bool = False
    media_max_bytes: int = 25 * 1024 * 1024
    media_bucket: str = "liberchat-media-dev"
    media_storage_endpoint: str = "http://localhost:9000"
    media_storage_access_key: str = "devkey"
    media_storage_secret_key: str = "devsecret"
    media_session_timeout_minutes: int = 5

    safer_api_key: str = ""

    post_default_expiry_hours: int = 72

    # Country code added to numbers typed in local form (0745... -> +255745...).
    default_country_code: str = "255"

    # TWILIO_PHONE_NUMBER may be a phone number or a registered sender name.
    # If any of the three is missing, codes are written to the server log
    # instead of being texted. That is for testing only.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
