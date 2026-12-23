from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, field_validator

from app.services.auth_service import normalize_phone

Phone = Annotated[str, AfterValidator(normalize_phone)]


class SignupStart(BaseModel):
    phone_number: Phone
    dob: date
    age_gate_accepted: bool
    handle: str = Field(..., min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.]+$")
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("age_gate_accepted")
    @classmethod
    def must_accept_gate(cls, v):
        if not v:
            raise ValueError("Safety notice must be accepted to continue.")
        return v

    @field_validator("dob")
    @classmethod
    def must_be_18(cls, v: date):
        today = date.today()
        age = today.year - v.year - ((today.month, today.day) < (v.month, v.day))
        if age < 18:
            raise ValueError("You must be 18 or older to use LiberChat.")
        if age > 120:
            raise ValueError("Enter your real date of birth.")
        return v


class OtpVerify(BaseModel):
    phone_number: Phone
    otp_code: str = Field(..., min_length=4, max_length=8)


class SignupComplete(BaseModel):
    user_id: str
    handle: str
    phone_verified: bool
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    phone_number: Phone
    password: str = Field(..., max_length=128)


class LoginResponse(BaseModel):
    user_id: str
    handle: str
    access_token: str
    token_type: str = "bearer"


class PasswordForgot(BaseModel):
    phone_number: Phone


class PasswordReset(BaseModel):
    phone_number: Phone
    code: str = Field(..., min_length=4, max_length=8)
    new_password: str = Field(..., min_length=8, max_length=128)
