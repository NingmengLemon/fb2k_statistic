"""Read-only database integrity checks."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Engine


@dataclass(frozen=True, slots=True)
class ForeignKeyIssue:
    table: str
    rowid: int | None
    parent: str
    constraint: int


@dataclass(frozen=True, slots=True)
class DatabaseCheck:
    integrity: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKeyIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.integrity == ["ok"] and not self.foreign_keys

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "integrity": self.integrity,
            "foreign_keys": [
                {
                    "table": issue.table,
                    "rowid": issue.rowid,
                    "parent": issue.parent,
                    "constraint": issue.constraint,
                }
                for issue in self.foreign_keys
            ],
        }

    def render(self) -> str:
        integrity = "ok" if self.integrity == ["ok"] else ", ".join(self.integrity)
        foreign_keys = "ok" if not self.foreign_keys else f"{len(self.foreign_keys)} issue(s)"
        lines = [
            f"integrity: {integrity}",
            f"foreign keys: {foreign_keys}",
        ]
        for issue in self.foreign_keys:
            lines.append(
                f"  {issue.table} row {issue.rowid} references missing "
                f"{issue.parent} (constraint {issue.constraint})"
            )
        return "\n".join(lines)


def check_database(engine: Engine) -> DatabaseCheck:
    with engine.connect() as connection:
        integrity = [str(row[0]) for row in connection.exec_driver_sql("PRAGMA integrity_check")]
        foreign_keys = [
            ForeignKeyIssue(
                table=str(row[0]),
                rowid=int(row[1]) if row[1] is not None else None,
                parent=str(row[2]),
                constraint=int(row[3]),
            )
            for row in connection.exec_driver_sql("PRAGMA foreign_key_check")
        ]
    return DatabaseCheck(integrity=integrity, foreign_keys=foreign_keys)
