import numpy as np

from app.detection import Scene


def image():
    img = np.full((240, 240, 3), 110, dtype=np.uint8)
    img[30:200, 28:31] = 75
    img[180:183, :] = 75
    return img


def test_brightness_is_not_delivery():
    scene = Scene()
    base = image()
    scene.update(base, 0)
    for t in range(5, 400, 5):
        assert scene.update(np.clip(base.astype(int) + 45, 0, 255).astype("uint8"), t) is None
    assert "Lighting" in scene.status


def test_brief_change_does_not_trigger():
    scene = Scene()
    base = image()
    scene.update(base, 0)
    changed = base.copy()
    changed[90:170, 80:160] = 210
    assert scene.update(changed, 5) is None
    for t in range(10, 300, 5):
        assert scene.update(base, t) is None


def test_persistent_change_after_visit_is_one_review_candidate():
    scene = Scene()
    base = image()
    scene.update(base, 0)
    scene.update(base, 5, person=True)
    changed = base.copy()
    changed[90:170, 80:160] = 210
    results = [scene.update(changed, t) for t in range(10, 300, 5)]
    events = [r for r in results if r]
    assert len(events) == 1
    assert events[0]["reason"] == "Persistent change after a visit"
    assert np.array_equal(events[0]["before"], base)


def test_person_occlusion_does_not_become_reference():
    scene = Scene()
    base = image()
    scene.update(base, 0)
    occluded = np.full_like(base, 210)
    for t in range(5, 300, 5):
        assert scene.update(occluded, t, person=True) is None
    assert np.array_equal(scene.reference_image, base)


def test_startup_waits_for_person_to_leave():
    scene = Scene()
    assert scene.update(image(), 0, person=True) is None
    assert scene.reference is None
    scene.update(image(), 10)
    assert scene.reference is not None


def test_approach_follows_any_camera_zone():
    from app.detection import in_delivery_approach

    assert in_delivery_approach((0.01, 0.01, 0.1, 0.15), (0, 0, 0.2, 0.2))
    assert not in_delivery_approach((0.7, 0.7, 0.9, 0.9), (0, 0, 0.2, 0.2))
    assert in_delivery_approach((0.7, 0.7, 0.9, 0.9), (0.75, 0.75, 0.2, 0.2))
