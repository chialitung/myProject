"""Map offline voices onto the meeting's existing identities without changing any text."""
from collections import Counter


def speaker_ids(item):
    return {t['speaker'] for t in item['turns'] if t['speaker']} | {int(k) for k in item.get('people', {})}


def proposals(item, segments):
    weights = Counter()
    matches = []
    pos = 0
    for turn in item['turns']:
        while pos < len(segments) and segments[pos][1] <= turn['start']:
            pos += 1
        overlap = Counter()
        for i in range(pos, len(segments)):
            a, b, cluster = segments[i]
            if a >= turn['end']:
                break
            samples = min(turn['end'], b) - max(turn['start'], a)
            if samples > 0:
                overlap[cluster] += samples
                if turn['speaker']:
                    weights[cluster, turn['speaker']] += samples
        matches.append(overlap)
    # Match each cluster to only one existing identity. A profile is never renumbered.
    mapping = {}
    for (cluster, identity), _ in weights.most_common():
        if cluster not in mapping and identity not in mapping.values():
            mapping[cluster] = identity
    last = max(speaker_ids(item), default=0)
    changes = []
    for turn, overlap in zip(item['turns'], matches):
        if turn.get('manual'):
            continue
        best = overlap.most_common(1)
        if not best or best[0][1] < 8000 or best[0][1] < 0.8 * sum(overlap.values()):
            changes.append(dict(start=turn['start'], speaker=None))
            continue
        label = best[0][0]
        if label not in mapping:
            last += 1
            mapping[label] = last
        if mapping[label] != turn['speaker']:
            changes.append(dict(start=turn['start'], speaker=mapping[label]))
    return changes
