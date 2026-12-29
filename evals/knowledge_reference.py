"""Create evaluation inputs and a separate oracle. No imports from the application."""
import json
import random
from pathlib import Path


def graphs(seed, count):
    rng = random.Random(seed)
    for i in range(count):
        size = rng.randrange(5, 13)
        edges = []
        dist = [[0 if a == b else 100 for b in range(size)] for a in range(size)]
        for a in range(size):
            for b in range(size):
                if a != b and rng.random() < .27:
                    kind = rng.choice(["depends", "depends", "next", "related"])
                    edges.append([a, b, kind])
                    if kind == "depends":
                        dist[a][b] = 1
        # All-pairs distances provide a reference independent of graph traversal order.
        for k in range(size):
            for a in range(size):
                for b in range(size):
                    dist[a][b] = min(dist[a][b], dist[a][k]+dist[k][b])
        root = rng.randrange(size)
        depth = rng.randint(1, 4)
        case = dict(size=size, root=root, edges=edges, depth=depth)
        expected = {key: {str(j): d for j, d in enumerate(line) if 0 < d <= depth}
                    for key, line in [("upstream", dist[root]), ("downstream", [r[root] for r in dist])]}
        yield f"G{i}", case, expected


# Four observation dates: Jan 1, Feb 1, Mar 1 and Apr 1. IDs below are local ordinals.
A = "生效日=2026-01-01"
B = "生效日=2026-02-01"
C = "生效日=2026-03-01"
END = "失效日=2026-03-01"
SWAP = "替代版本ID=1"
VERSIONS = [
    ([[A], [B, SWAP], ["效力=草案"]], [1, 2, 2, 2]),
    ([[A, END], ["效力=已否决"]], [1, 1, None, None]),
    ([[A], [B]], [1, "conflict", "conflict", "conflict"]),
    ([[A], [B, END, SWAP]], [1, 2, None, None]),
    ([[C], ["效力=草案"]], [None, None, 1, 1]),
    ([[], ["效力=草案"]], ["unknown"] * 4),
    ([[A], ["生效日=2026-02-30"]], ["invalid"] * 4),
    ([[A], [B, "替代版本ID=2"]], ["invalid"] * 4),
    ([[A], [B, SWAP], [C, "替代版本ID=2"]], [1, 2, 3, 3]),
    ([[A, END], [C]], [1, 1, 2, 2]),
    ([[A], [B, "效力=草案"]], ["invalid"] * 4),
    ([[A], [B, "生效日=2026-05-01"]], ["invalid"] * 4),
]


def freeze(root: Path, seed: int, count: int = 32):
    root.mkdir(parents=True, exist_ok=False)
    cases = list(graphs(seed, count))
    cases += [(f"V{i}", {"tags": tags}, expected) for i, (tags, expected) in enumerate(VERSIONS)]
    for field, col in [("inputs", 1), ("expected", 2)]:
        (root / f"{field}.json").write_text(json.dumps({row[0]: row[col] for row in cases},
                                                      ensure_ascii=False, indent=2), encoding="utf8")
