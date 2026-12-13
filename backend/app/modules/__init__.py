from importlib import import_module
from pkgutil import iter_modules


def discover_models() -> None:
    for module in iter_modules(__path__):
        try:
            import_module(f"{__name__}.{module.name}.models")
        except ModuleNotFoundError as exc:
            if exc.name != f"{__name__}.{module.name}.models":
                raise
