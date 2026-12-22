from decimal import Decimal
from email.headerregistry import Address
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from app.models import Diet
from app.schemas.catalogue import Allergen


def lower(value):
    return value.strip().lower() if isinstance(value, str) else value


def email_address(value: str) -> str:
    try:
        parsed = Address(addr_spec=value)
    except Exception:
        raise ValueError("Invalid email address") from None
    if not parsed.username or "." not in parsed.domain or parsed.addr_spec != value:
        raise ValueError("Invalid email address")
    for label in parsed.domain.split("."):
        if (
            not label
            or len(label) > 63
            or not label.replace("-", "").isalnum()
            or label.startswith("-")
            or label.endswith("-")
        ):
            raise ValueError("Invalid email domain")
    return value


ALIASES = {
    "peanuts": "peanut",
    "tree_nuts": "tree_nut",
    "milk": "dairy",
    "eggs": "egg",
    "soya": "soy",
}


def allergen(value):
    if isinstance(value, str):
        key = "_".join(value.lower().split())
        return ALIASES.get(key, key)
    return value


City = Annotated[
    Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"],
    BeforeValidator(lambda v: v.strip().title() if isinstance(v, str) else v),
]
Email = Annotated[str, Field(max_length=254), BeforeValidator(lower), AfterValidator(email_address)]
DietValue = Annotated[Diet, BeforeValidator(lower)]
Allergens = Annotated[
    list[Annotated[Allergen, BeforeValidator(allergen)]],
    Field(max_length=64),
    AfterValidator(lambda v: list(dict.fromkeys(v))),
]
Budget = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Street = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class LoginRequest(Request):
    email: Email
    password: SecretStr = Field(min_length=8, max_length=128)


class Location(Request):
    address: Street | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None

    @model_validator(mode="after")
    def pair(self) -> Self:
        if ("latitude" in self.model_fields_set) != ("longitude" in self.model_fields_set) or (
            self.latitude is None
        ) != (self.longitude is None):
            raise ValueError("Supply or clear both coordinates together")
        return self


class SignupRequest(Location, LoginRequest):
    name: Name
    city: City
    diet: DietValue
    allergens: Allergens
    default_budget: Budget = Decimal("500")


class ProfileUpdate(Location):
    name: Name | None = None
    city: City | None = None
    diet: DietValue | None = None
    allergens: Allergens | None = None
    default_budget: Budget | None = None

    @model_validator(mode="after")
    def reject_null_fields(self) -> Self:
        for key in self.model_fields_set - {"address", "latitude", "longitude"}:
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        return self


class ProfileResponse(Location):
    model_config = ConfigDict(from_attributes=True)
    name: str
    city: City
    diet: Diet
    allergens: list[Allergen]
    default_budget: Decimal


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str


class EvalTokenRequest(Request):
    city: City
    diet: DietValue
    allergens: Allergens
    budget: Budget = Decimal("500")


class EvalTokenResponse(BaseModel):
    token: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
