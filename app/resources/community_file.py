"""The `resource_categories:` section of community.yaml."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, Field
from sqlalchemy.orm import Session

from app.base.community import FileSection, unique_slugs
from app.resources import categories

Categories = Annotated[
    list[categories.CategorySpec], Field(min_length=1), AfterValidator(unique_slugs)
]


def _check(config: Any) -> None:
    seen: dict[str, str] = {}
    for i, spec in enumerate(config.resource_categories):
        for word in sorted(spec.words()):
            if word in seen and seen[word] != spec.slug:
                raise ValueError(
                    f"resource_categories[{i}] ({spec.slug}): {word!r} already means {seen[word]}"
                )
            seen[word] = spec.slug


def _seed(db: Session, config: Any) -> dict[str, Any]:
    for spec in config.resource_categories:
        categories.create(db, spec)
    return {"resource_categories": [s.model_dump(mode="json") for s in config.resource_categories]}


SECTION = FileSection(fields={"resource_categories": (Categories, ...)}, seed=_seed, check=_check)
