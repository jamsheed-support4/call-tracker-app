"""The storage interface every recording backend implements.

Services never pick a backend themselves: they call app.storage.get_storage().
"""
from abc import ABC, abstractmethod
from typing import BinaryIO, NamedTuple


class FileNotFound(Exception):
    """get()/open(): no file with that key. Any other failure (network,
    credentials, a missing bucket or directory) is raised as-is."""


class StoredFile(NamedTuple):
    data: bytes
    content_type: str


class StoredStream(NamedTuple):
    """An open stored file: read it in chunks with body.read(n), then close it."""
    body: BinaryIO
    size: int  # bytes
    content_type: str


class StorageBackend(ABC):
    @abstractmethod
    def put(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        """Store the file's contents under `key`, replacing any file already
        there. Reads `fileobj` from its current position, in chunks."""

    @abstractmethod
    def get(self, key: str) -> StoredFile:
        """The stored bytes and content type. Raises FileNotFound when missing."""

    @abstractmethod
    def open(self, key: str) -> StoredStream:
        """The stored file, open for reading in chunks. The caller must close
        `body`. Raises FileNotFound when missing."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the file. Deleting a key that doesn't exist is not an error."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Whether a file is stored under `key`."""
