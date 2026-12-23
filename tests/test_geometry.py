from taktview.geometry import bbox_iou, detection_in_zone, point_in_polygon
from taktview.models import Detection

SQUARE = [(0.1, 0.1), (0.5, 0.1), (0.5, 0.5), (0.1, 0.5)]


def test_point_inside_polygon() -> None:
    assert point_in_polygon(0.3, 0.3, SQUARE)
    assert not point_in_polygon(0.8, 0.8, SQUARE)


def test_point_on_edge_counts_inside() -> None:
    assert point_in_polygon(0.1, 0.3, SQUARE)


def test_detection_center_maps_to_zone() -> None:
    inside = Detection("person", 0.9, (0.2, 0.2, 0.3, 0.4))
    outside = Detection("person", 0.9, (0.7, 0.7, 0.9, 0.9))
    assert detection_in_zone(inside, SQUARE)
    assert not detection_in_zone(outside, SQUARE)


def test_bbox_iou_fallback_for_large_box() -> None:
    # Center sits just outside the square, but the box still overlaps the zone.
    straddling = Detection("person", 0.9, (0.05, 0.2, 0.55, 0.48))
    assert bbox_iou(straddling.bbox, (0.1, 0.1, 0.5, 0.5)) > 0.08
    assert detection_in_zone(straddling, SQUARE)
