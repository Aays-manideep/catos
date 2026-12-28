"""Request bodies for people and roles."""

from typing import Optional

from pydantic import BaseModel, Field


class ProductAssignments(BaseModel):
    product_owner: list[int] = Field(default_factory=list, description="Data product ids this person owns")
    data_steward: list[int] = Field(default_factory=list, description="Data product ids this person stewards")


class UserIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    display_name: Optional[str] = Field(None, max_length=100)
    roles: list[str] = Field(default_factory=list)
    products: ProductAssignments = Field(default_factory=ProductAssignments)


class UserUpdate(BaseModel):
    display_name: Optional[str] = Field(None, max_length=100)
    is_active: Optional[bool] = None
    roles: Optional[list[str]] = None
    products: Optional[ProductAssignments] = None
