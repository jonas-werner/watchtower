"""Local temporal change candidates, deliberately not a parcel classifier.

Candidates are reviewed by a person. No notifications or cloud calls exist in
this implementation. Lighting changes are rejected rather than learned as
deliveries. The model must be field-validated before enabling delivery alerts.
"""

import cv2
import numpy as np


class Scene:
    def __init__(self, settle=45, unattended=180):
        self.reference = None
        self.previous = None
        self.reference_image = None
        self.since = None
        self.last_person = -1e9
        self.last_event = -1e9
        self.settle = settle
        self.unattended = unattended
        self.regime = None
        self.regime_since = None
        self.status = "Learning the empty scene"

    @staticmethod
    def features(image):
        small = cv2.resize(image, (240, 240))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        # Subtract local illumination to retain boundaries without absolute brightness.
        detail = gray - cv2.GaussianBlur(gray, (0, 0), 7)
        return gray, detail

    def update(self, image, now, person=False):
        gray, detail = self.features(image)
        if person and self.reference is None:
            self.last_person = now
            self.status = "Waiting for a clear view before learning reference"
            return None
        if self.reference is None:
            self.reference = (gray, detail)
            self.reference_image = image.copy()
            self.previous = detail
            self.status = "Monitoring · review only"
            return None
        if person:
            self.last_person = now
            self.since = None
            self.previous = detail
            self.status = "Visit in progress"
            return None
        basegray, basedetail = self.reference
        brightness = abs(float(np.median(gray)) - float(np.median(basegray)))
        changed = np.abs(detail - basedetail) > 14
        fraction = float(changed.mean())
        unstable = float((np.abs(detail - self.previous) > 12).mean()) > 0.025
        self.previous = detail
        if brightness > 35 or fraction > 0.45:
            self.since = None
            if self.regime_since is None:
                self.regime_since = now
            self.status = "Lighting transition · waiting for stability"
            # Do not silently absorb a possible parcel. Reinitialization is explicit.
            return None
        self.regime_since = None
        if fraction < 0.012:
            self.since = None
            self.status = "Monitoring · review only"
            return None
        if unstable or now - self.last_person < 15:
            self.since = None
            self.status = "Waiting for the scene to settle"
            return None
        if self.since is None:
            self.since = now
        after_visit = now - self.last_person < 300
        required = self.settle if after_visit else self.unattended
        self.status = "Checking a persistent change"
        if now - self.since < required or now - self.last_event < 60:
            return None
        # One scene event, not a repeated alert loop. Keep both evidence images.
        result = {
            "before": self.reference_image.copy(),
            "after": image.copy(),
            "reason": "Persistent change after a visit"
            if after_visit
            else "Persistent unattended scene change",
        }
        self.reference = (gray, detail)
        self.reference_image = image.copy()
        self.since = None
        self.last_event = now
        self.status = "Change saved for review"
        return result


def in_delivery_approach(box, roi, margin=0.15):
    """Person overlaps the configured delivery zone or its immediate surroundings."""
    x, y, w, h = roi
    x1, y1, x2, y2 = box
    return (
        x2 > max(0, x - margin)
        and x1 < min(1, x + w + margin)
        and y2 > max(0, y - margin)
        and y1 < min(1, y + h + margin)
    )
