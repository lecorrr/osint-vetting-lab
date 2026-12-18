"""The package's exceptions. Entry points turn them into HTTP answers or CLI messages."""


class VetlabError(Exception):
    """Base class for every error this package raises on purpose."""


class InvalidInputError(VetlabError):
    """Input that fails validation at a boundary: a request, a file, a config value."""


class ConfigError(InvalidInputError):
    """A configuration file or setting that cannot be used."""


class NotFoundError(VetlabError):
    """The object does not exist, or the caller may not know that it exists."""


class ForbiddenError(VetlabError):
    """The caller is known and may see the object, but may not do this to it."""


class ConflictError(VetlabError):
    """The object's state does not allow the action (an approved case, a missing consent)."""


class SourceError(VetlabError):
    """An external source failed or answered with something unusable."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source


class DataFormatError(InvalidInputError):
    """A downloaded or imported data file that does not have the expected shape."""


class AuthenticationError(VetlabError):
    """No valid credentials: the caller is not known."""
