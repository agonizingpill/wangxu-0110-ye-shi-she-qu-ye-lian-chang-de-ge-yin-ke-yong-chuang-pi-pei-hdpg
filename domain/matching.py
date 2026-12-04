"""Maximum-cardinality, then maximum-weight, assignment of ensembles to windows.

The rehearsal desk books several ensembles together.  Picking each ensemble's
single favourite window in turn can squeeze out ensembles with fewer options,
so the batch plan solves the whole bipartite assignment at once: first place
the largest possible number of ensembles, and among those plans keep the one
with the highest total recommendation score.

A successive shortest-path min-cost flow over integer costs gives both
objectives lexicographically: every edge carries a large cardinality penalty
and a small score term, so one extra placement always outweighs any score
difference.  Node and edge iteration is ordered, which keeps the flow
deterministic when several plans tie.
"""
from collections import deque

# Larger than the maximum possible total score term (at most 15 edges, each
# carrying a score below 8), while staying a small exact integer.
CARDINALITY_WEIGHT = 10_000
SCORE_SCALE = 100_000


def _edge(graph, source, target, capacity, cost):
    forward = [target, len(graph[target]), capacity, cost]
    backward = [source, len(graph[source]), 0, -cost]
    graph[source].append(forward)
    graph[target].append(backward)
    return forward


def best_assignment(options):
    """Return (assignments, total_score) for the optimal plan.

    ``options`` maps each ensemble key to an iterable of
    ``(window, score)`` pairs.  Assignments is a list of
    ``(ensemble, window, score)`` following the input ensemble order; windows
    are used at most once.
    """
    ensembles = list(options)
    windows = sorted({window for pairs in options.values() for window, _ in pairs})
    window_index = {window: position for position, window in enumerate(windows)}
    source = 0
    ensemble_nodes = [position + 1 for position in range(len(ensembles))]
    window_nodes = [1 + len(ensembles) + position for position in range(len(windows))]
    sink = 1 + len(ensembles) + len(windows)
    graph = [[] for _ in range(sink + 1)]
    choice_edges = {}
    for position, ensemble in enumerate(ensembles):
        ensemble_node = ensemble_nodes[position]
        _edge(graph, source, ensemble_node, 1, 0)
        for window, score in options[ensemble]:
            cost = CARDINALITY_WEIGHT - round(score * SCORE_SCALE)
            edge = _edge(graph, ensemble_node, window_nodes[window_index[window]], 1, cost)
            choice_edges[(ensemble_node, window_nodes[window_index[window]])] = (ensemble, window, score)
    for window_node in window_nodes:
        _edge(graph, window_node, sink, 1, 0)

    flow = 0
    while True:
        distance = [None] * len(graph)
        previous = [None] * len(graph)
        distance[source] = 0
        queue = deque([source])
        queued = {source}
        while queue:
            node = queue.popleft()
            queued.remove(node)
            for edge_index, edge in enumerate(graph[node]):
                target, reverse_index, capacity, cost = edge
                if capacity <= 0:
                    continue
                candidate = distance[node] + cost
                if distance[target] is None or candidate < distance[target]:
                    distance[target] = candidate
                    previous[target] = (node, edge_index)
                    if target not in queued:
                        queue.append(target)
                        queued.add(target)
        if previous[sink] is None:
            break
        node = sink
        while node != source:
            previous_node, edge_index = previous[node]
            edge = graph[previous_node][edge_index]
            edge[2] -= 1
            graph[node][edge[1]][2] += 1
            node = previous_node
        flow += 1

    assignments = []
    total = 0.0
    for position, ensemble in enumerate(ensembles):
        ensemble_node = ensemble_nodes[position]
        for edge in graph[ensemble_node]:
            target, reverse_index, capacity, cost = edge
            if capacity == 0 and target in window_nodes:
                entry = choice_edges[(ensemble_node, target)]
                assignments.append(entry)
                total += entry[2]
    assignments.sort(key=lambda entry: (ensembles.index(entry[0]), entry[1]))
    return assignments, round(total, 5)
