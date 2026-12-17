from pydantic import BaseModel, Field


class PageParams(BaseModel):
    page: int = Field(1, ge=1)
    limit: int = Field(20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    limit: int
    total_pages: int


def paginate[T](items: list[T], total: int, params: PageParams) -> Page[T]:
    total_pages = (total + params.limit - 1) // params.limit if params.limit else 0
    return Page(
        items=items,
        total=total,
        page=params.page,
        limit=params.limit,
        total_pages=total_pages,
    )
