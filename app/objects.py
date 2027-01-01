"""Full-frame detection categories and event suppression."""

GROUPS = {
    "people": [0],
    "vehicles": [1, 2, 3, 5, 7],
    "animals": [14, 15, 16, 17, 18, 19, 20, 21, 22, 23],
}


def classes_for(groups):
    return sorted({cls for group in groups for cls in GROUPS[group]})


class Presence:
    def __init__(self):
        self.labels = set()
        self.last_seen = 0
        self.last_event = float("-inf")

    def update(self, detections, now):
        labels = {d["label"] for d in detections}
        if not labels:
            if now - self.last_seen >= 30:
                self.labels.clear()
            return False
        self.last_seen = now
        if labels - self.labels and now - self.last_event >= 60:
            self.labels = labels
            self.last_event = now
            return True
        return False
