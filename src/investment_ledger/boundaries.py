"""Trusted adapters construct principals. Untrusted payloads never do."""

from dataclasses import dataclass

MIB = 1 << 20


@dataclass(frozen=True)
class Principal:
    profile: str
    actor: str
    accounts: tuple = ()

    def authorize(self, capability, account=None):
        if self.profile == "local_private":
            if (
                capability == "read"
                or self.actor == "local"
                or (self.actor == "agent" and capability == "draft")
            ):
                return
        if self.profile == "remote_restricted" and capability == "summary" and account in self.accounts:
            return
        raise PermissionError("not_available_in_remote_mode")


LOCAL = Principal("local_private", "local")


def bounded(path, limit=2 * MIB):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input size limit exceeded")
    return data
