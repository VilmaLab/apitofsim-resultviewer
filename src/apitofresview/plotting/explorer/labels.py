"""Presentation of the Explorer's existing species, pathway and tree identities."""

from dataclasses import replace
from html import escape

from ...cluster_labels import ClusterLabel


class ExplorerLabels:
    def __init__(self, db, structures, pathways, tree, enabled):
        self.enabled = enabled
        self.entries = {}
        if not structures:
            return

        def register(name, text, html):
            self.entries[name] = ClusterLabel(text, html)

        rows = db.db.execute(
            """select pathway_id, cluster_id, cluster_common_name, product1_id,
                      product1_common_name, product1_charge, product2_id,
                      product2_common_name, product2_charge
               from pathway_report where pathway_id = any(?)""",
            [pathways["pathway_id"].to_list()],
        ).fetchall()

        def species(i, name):
            entry = structures.get(i, ClusterLabel(name, escape(name)))
            register(name, entry.text, entry.html)
            register("→ " + name, "→ " + entry.text, "→ " + entry.html)
            register(
                f"{name} → {name}",
                f"{entry.text} → {entry.text}",
                f"{entry.html} → {entry.html}",
            )
            return entry

        for _, parent, name, first, left, q1, second, right, q2 in rows:
            a, b, c = (
                species(parent, name),
                species(first, left),
                species(second, right),
            )
            register(
                f"{name} → {left} + {right}",
                f"{a.text} → {b.text} + {c.text}",
                f"{a.html} → {b.html} + {c.html}",
            )
            charged = [(n, v) for n, v, q in [(left, b, q1), (right, c, q2)] if q]
            if charged:
                for prefix in ("", "→ "):
                    register(
                        prefix + " + ".join(n for n, _ in charged),
                        prefix + " + ".join(v.text for _, v in charged),
                        prefix + " + ".join(v.html for _, v in charged),
                    )

        if tree:
            # Build complete route descriptions through the tree's branch IDs.
            # Display strings never become keys for counts, colors or selection.
            variants = []
            for attr in ("text", "html"):

                def display(name):
                    return getattr(
                        self.entries.get(name, ClusterLabel(name, escape(name))), attr
                    )

                formatted = replace(
                    tree,
                    species={
                        i: getattr(species(i, n), attr) for i, n in tree.species.items()
                    },
                    pathways={i: display(n) for i, n in tree.pathways.items()},
                    daughters={i: display(n) for i, n in tree.daughters.items()},
                )
                variants.append(
                    formatted.leaf_labels()
                    | {("short", k): v for k, v in formatted.short_labels().items()}
                )
            for key, name in (
                tree.leaf_labels()
                | {("short", k): v for k, v in tree.short_labels().items()}
            ).items():
                register(name, variants[0][key], variants[1][key])

    def text(self, name):
        return (
            self.entries[name].text if self.enabled and name in self.entries else name
        )

    def html(self, name):
        return (
            self.entries[name].html
            if self.enabled and name in self.entries
            else escape(name)
        )
