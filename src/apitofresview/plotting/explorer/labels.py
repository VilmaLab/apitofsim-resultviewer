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

        formats = ("text", "html", "label_html")

        def register(pattern, names, entries):
            self.entries[pattern.format(*names)] = ClusterLabel(
                *(
                    pattern.format(*(getattr(entry, attr) for entry in entries))
                    for attr in formats
                )
            )

        rows = db.db.execute(
            """select pathway_id, cluster_id, cluster_common_name, product1_id,
                      product1_common_name, product1_charge, product2_id,
                      product2_common_name, product2_charge
               from pathway_report where pathway_id = any(?)""",
            [pathways["pathway_id"].to_list()],
        ).fetchall()

        def species(i, name):
            entry = structures.get(i, ClusterLabel.plain(name))
            self.entries[name] = entry
            register("→ {}", [name], [entry])
            register("{} → {}", [name, name], [entry, entry])
            return entry

        for _, parent, name, first, left, q1, second, right, q2 in rows:
            a, b, c = (
                species(parent, name),
                species(first, left),
                species(second, right),
            )
            register("{} → {} + {}", [name, left, right], [a, b, c])
            charged = [(n, v) for n, v, q in [(left, b, q1), (right, c, q2)] if q]
            if charged:
                names, entries = zip(*charged)
                for prefix in ("", "→ "):
                    register(prefix + " + ".join(["{}"] * len(charged)), names, entries)

        if tree:
            # Build complete route descriptions through the tree's branch IDs.
            # Display strings never become keys for counts, colors or selection.
            variants = []
            for attr in formats:

                def display(name):
                    return getattr(
                        self.entries.get(name, ClusterLabel.plain(name)), attr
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
                self.entries[name] = ClusterLabel(
                    *(variant[key] for variant in variants)
                )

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

    def label_html(self, name):
        return (
            self.entries[name].label_html
            if self.enabled and name in self.entries
            else escape(name)
        )
