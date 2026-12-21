"""Constituent labels for plain text and HTML presentation."""

import json
from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class ClusterLabel:
    text: str
    html: str
    label_html: str

    @classmethod
    def plain(cls, name):
        return cls(name, escape(name), escape(name))


def structure_labels(connection, ids=None):
    """Read display names and their ordered parts from the same structural basis."""
    rows = connection.execute(
        """select n.cluster_id, n.structure_name, c.common_name, s.constituents
        from cluster_constituent_names n join cluster c on c.id = n.cluster_id
        join cluster_structure s on s.cluster_id = n.cluster_id and s.basis = 'constituents'"""
        + (" where n.cluster_id = any(?)" if ids is not None else ""),
        [list(ids)] if ids is not None else [],
    ).fetchall()
    return {
        cluster: constituent_label(text, name, json.loads(parts))
        for cluster, text, name, parts in rows
    }


def constituent_label(text, name, parts):
    """Format the same constituent pills for database and in-memory clusters."""
    static_pills = []
    label_pills = []
    for part in parts:
        charge = int(part["charge"])
        magnitude = str(abs(charge)) if abs(charge) > 1 else ""
        sign = "+" if charge > 0 else "-" if charge < 0 else ""
        formula = part["formula"].translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))
        formula += (magnitude + sign).translate(
            str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
        )
        attributes = (
            f'charge="{charge}" count="{int(part["count"])}" '
            f'common-name="{escape(part.get("common_name") or "")}"'
        )
        for mode, pills in (("static", static_pills), ("label", label_pills)):
            pills.append(
                f'<molecule-pill mode="{mode}" {attributes}>{escape(formula)}</molecule-pill>'
            )
    group = (
        f'aria-label="{escape(text)}" '
        'style="display:inline-flex;align-items:baseline;gap:2px;white-space:nowrap"'
    )
    return ClusterLabel(
        text,
        f'<span role="img" title="{escape(name)}" {group}>{"".join(static_pills)}</span>',
        f'<span role="group" {group}>{"".join(label_pills)}</span>',
    )
