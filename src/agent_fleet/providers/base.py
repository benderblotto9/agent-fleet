"""Provider interface. Every cloud adapter implements this, and nothing above it names a cloud."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Instance:
    id: str
    name: str
    public_ip: str | None
    status: str
    tags: dict[str, str] = field(default_factory=dict)


class InstanceNotFound(LookupError):
    """The provider reports no instance with this id."""


class Provider(ABC):
    """Minimal cloud surface the fleet core depends on."""

    name: str

    @abstractmethod
    def create_instance(
        self,
        *,
        name: str,
        size: str,
        region: str,
        image: str,
        user_data: str,
        tags: dict[str, str],
        ssh_key_ids: list[str],
    ) -> Instance: ...

    @abstractmethod
    def destroy_instance(self, instance_id: str) -> None: ...

    @abstractmethod
    def list_instances(self, tag: str) -> list[Instance]: ...

    @abstractmethod
    def get_instance(self, instance_id: str) -> Instance: ...
