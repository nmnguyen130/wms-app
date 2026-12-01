from fastapi import Query
from pydantic import BaseModel, ConfigDict


class PageParams(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int = Query(1, ge=1)
    limit: int = Query(20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    limit: int
    pages: int


def paginate[T](items: list[T], total: int, params: PageParams) -> Page[T]:
    pages = (total + params.limit - 1) // params.limit if params.limit else 0
    return Page(
        items=items,
        total=total,
        page=params.page,
        limit=params.limit,
        pages=pages,
    )
