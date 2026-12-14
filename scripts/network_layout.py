#!/usr/bin/env python3
"""Compute reproducible drawing coordinates for the shared-instrument network.

Input contains nodeCount and undirected [a, b, shared, joint] edges over stable
record ordinals. Output is [x, y, group] in ordinal order on a 16-bit grid.
Groups only guide drawing. They carry no historical or identity assertions.
"""

import argparse
from collections import defaultdict
import json
from math import cos, hypot, log, pi, sin, sqrt
from pathlib import Path
from random import Random


ASPECT = 1.6
GOLDEN_ANGLE = pi * (3 - sqrt(5))
RESOLUTION = 4
MIN_GROUP = 16


def adjacency(data):
    count = data["nodeCount"]
    if type(count) is not int or count < 0:
        raise ValueError("Invalid node count")
    graph = [{} for _ in range(count)]
    for a, b, shared, joint in sorted(data["edges"]):
        if (any(type(v) is not int for v in (a, b, shared, joint))
                or not (0 <= a < b < count) or b in graph[a] or shared < 1 or joint < 0):
            raise ValueError(f"Invalid or duplicate pair {a}, {b}")
        # Limit the influence of repeated associations without losing weak links.
        graph[a][b] = graph[b][a] = round(1000 * (1 + log(shared)))
    return graph


def communities(graph):
    """Louvain local moves and coarsening with integer modularity gains."""
    groups = [[i] for i in range(len(graph))]
    random = Random(1891)
    for _ in range(10):
        mass = [sum(row.values()) for row in graph]
        total = sum(mass)
        cluster_mass = mass.copy()
        labels = list(range(len(graph)))
        order = [i for i in labels if mass[i]]
        for _ in range(32):
            changed = False
            random.shuffle(order)
            for i in order:
                old = labels[i]
                cluster_mass[old] -= mass[i]
                links = defaultdict(int)
                for j, weight in graph[i].items():
                    if j != i:
                        links[labels[j]] += weight

                def gain(group):
                    return total * links[group] - RESOLUTION * mass[i] * cluster_mass[group]

                best = max(links.keys() | {old}, key=lambda group: (gain(group), -group))
                if gain(best) > gain(old):
                    labels[i] = best
                    changed = True
                cluster_mass[labels[i]] += mass[i]
            if not changed:
                break
        ids = {value: i for i, value in enumerate(sorted(set(labels)))}
        if len(ids) == len(graph):
            break
        parents = [ids[label] for label in labels]
        next_groups = [[] for _ in ids]
        next_graph = [defaultdict(int) for _ in ids]
        for i, row in enumerate(graph):
            group = parents[i]
            next_groups[group].extend(groups[i])
            for j, weight in row.items():
                next_graph[group][parents[j]] += weight
        graph, groups = next_graph, next_groups
    return groups


def display_groups(graph):
    # Small groups with ties to larger ones share a zoom target with their
    # strongest neighbour. Tiny disconnected components retain separate discs.
    groups = communities(graph)
    owner = {node: i for i, group in enumerate(groups) for node in group}
    for i in sorted(range(len(groups)), key=lambda g: len(groups[g])):
        if len(groups[i]) >= MIN_GROUP:
            continue
        links = defaultdict(int)
        for node in groups[i]:
            for j, weight in graph[node].items():
                if owner[j] != i:
                    links[owner[j]] += weight
        if links:
            best = max(links, key=lambda g: (links[g], -g))
            groups[best].extend(groups[i])
            for node in groups[i]:
                owner[node] = best
            groups[i].clear()
    groups = [sorted(group) for group in groups if group and graph[group[0]]]
    groups.sort(key=lambda group: (-len(group), group[0]))
    small = [group for group in groups if len(group) < MIN_GROUP]
    large = [group for group in groups if len(group) >= MIN_GROUP]
    return large, small


def pack(groups, graph, patch_radius):
    """Place dense groups near one another without overlapping their extents."""
    owner = {node: i for i, group in enumerate(groups) for node in group}
    placed = []
    radii = [sqrt(len(group)) + 1.8 for group in groups]
    if patch_radius:
        radii.append(patch_radius)
    for i, radius in enumerate(radii):
        if not i:
            placed.append((0, 0, radius))
            continue
        links = defaultdict(int)
        for u in groups[i] if i < len(groups) else []:
            for v, weight in graph[u].items():
                j = owner.get(v, i)
                if j < i:
                    links[j] += weight
        total = sum(links.values()) or 1
        best = None
        for x, y, r in placed:
            for k in range(48):
                a = k * pi / 24
                px = x + (r + radius) * cos(a)
                py = y + (r + radius) * sin(a)
                if any(hypot(px - cx, py - cy) < radius + cr - 1e-6 for cx, cy, cr in placed):
                    continue
                proximity = sum(w * hypot(px - placed[j][0], py - placed[j][1]) for j, w in links.items())
                score = hypot(px / ASPECT, py) + 0.6 * proximity / total
                candidate = (score, px, py)
                if best is None or candidate < best:
                    best = candidate
        placed.append((*best[1:], radius))
    return placed


def spiral(i):
    radius = sqrt(i + 0.5)
    return radius * cos(i * GOLDEN_ANGLE), radius * sin(i * GOLDEN_ANGLE)


def arrange(group, graph):
    """Diffuse neighbour positions, then assign distinct sites by spatial rank."""
    nodes = set(group)
    local = {i: [(j, w) for j, w in graph[i].items() if j in nodes] for i in nodes}
    mass = {i: max(1, sum(w for j, w in local[i])) for i in nodes}
    positions = {node: spiral(i) for i, node in enumerate(group)}
    for step in range(18):
        updated = {}
        for i in group:
            x, y = positions[i]
            sx, sy = x * mass[i], y * mass[i]
            for j, weight in local[i]:
                sx += weight * positions[j][0]
                sy += weight * positions[j][1]
            updated[i] = sx / (2 * mass[i]), sy / (2 * mass[i])
        positions = updated
        if step % 3 == 2:
            # Stretch thin regions before the next diffusion pass.
            ranks = []
            for axis in (0, 1):
                order = sorted(group, key=lambda i: positions[i][axis])
                ranks.append({i: idx for idx, i in enumerate(order)})
            positions = {i: (ranks[0][i], ranks[1][i]) for i in group}

    def assign(members, sites):
        if len(members) == 1:
            yield members[0], sites[0]
            return
        xs, ys = zip(*sites)
        axis = 0 if max(xs) - min(xs) >= max(ys) - min(ys) else 1
        members.sort(key=lambda i: positions[i][axis])
        sites.sort(key=lambda pt: pt[axis])
        mid = len(sites) // 2
        yield from assign(members[:mid], sites[:mid])
        yield from assign(members[mid:], sites[mid:])

    return assign(group.copy(), [spiral(i) for i in range(len(group))])


def layout(data):
    graph = adjacency(data)
    if not graph:
        return []
    groups, small = display_groups(graph)
    spacing = 1.25 * sqrt(len(small[0])) if small else 0
    centers = pack(groups, graph, spacing * (sqrt(len(small)) + 1))
    result = [None] * len(graph)
    for g, members in enumerate(groups):
        cx, cy, _ = centers[g]
        for i, (x, y) in arrange(members, graph):
            result[i] = (cx + x, cy + y, g)

    # Keep disconnected components apart within a single compact zoom target.
    for k, members in enumerate(small):
        cx, cy, _ = centers[-1]
        u, v = spiral(k)
        for i, (dx, dy) in arrange(members, graph):
            result[i] = (cx + u * spacing + dx * .8, cy + v * spacing + dy * .8, len(groups))

    # Reserve a separate strip for records without any edges.
    left = min((x - r for x, y, r in centers), default=0)
    right = max((x + r for x, y, r in centers), default=sqrt(len(graph) * ASPECT) * 2)
    bottom = max((y + r for x, y, r in centers), default=0)
    columns = max(1, int((right - left) / 2))
    for k, i in enumerate(i for i, row in enumerate(graph) if not row):
        row, col = divmod(k, columns)
        result[i] = (left + 1 + col * 2, bottom + 3 + row * 2, -1)

    xs, ys, _ = zip(*result)
    xmin, ymin = min(xs), min(ys)
    dx, dy = max(xs) - xmin, max(ys) - ymin
    scaled = [[round(65535 * (x - xmin) / dx) if dx else 32768,
               round(65535 * (y - ymin) / dy) if dy else 32768, g] for x, y, g in result]
    if len({(x, y) for x, y, _ in scaled}) != len(graph):
        raise ValueError("Layout exceeds coordinate resolution")
    return scaled


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("Use a separate output file")
    coordinates = layout(json.loads(args.input.read_bytes()))
    args.output.write_text(json.dumps(coordinates, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
