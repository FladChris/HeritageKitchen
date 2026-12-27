from pydantic import Field

from app.api.schemas.base_schema import BaseRequest, BaseSchema


class RecipeImportRequest(BaseRequest):
    url: str = Field(
        min_length=1,
        max_length=2048,
        description="Public web address of the recipe page.",
        examples=["https://example.com/recipes/apple-pie"],
    )


class RecipeImportStep(BaseSchema):
    heading: str | None = Field(description="Optional section heading shown above this step.")
    instruction: str = Field(description="Instruction for this recipe step.")


class RecipeImportResponse(BaseSchema):
    title: str | None = Field(description="Title found on the page.")
    summary: str | None = Field(description="Short description found on the page.")
    preparation_time: int | None = Field(description="Preparation time in minutes.")
    cooking_time: int | None = Field(description="Cooking time in minutes.")
    servings: int | None = Field(description="Number of servings.")
    ingredients: list[str] = Field(
        description="Ingredient lines as written on the page.", examples=[["250 g Mehl"]]
    )
    steps: list[RecipeImportStep] = Field(description="Preparation steps in order.")
    source_url: str = Field(description="Address the recipe was read from.")
