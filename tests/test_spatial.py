from steam_frame_mcp.spatial import (
    NEIGHBOR_SPACING_M,
    Chaperone,
    Panel,
    Vec3,
    chaperone_from_play_area,
    clamp_to_chaperone,
    compute_staging_point,
    controller_aim_point,
    cursor_first_sequence,
    hmd_axes,
    matrix_from_pose,
    normalize_controllers,
    park_beside_panel,
    point_overlaps_panel,
)


def test_panel_avoidance_moves_off_overlapping_panel() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    panel = Panel("main", Vec3(0.0, 1.48, -1.0), width_m=1.2)
    chap = chaperone_from_play_area(2.0, 2.0)
    result = compute_staging_point(hmd, [panel], chap)
    assert result.avoided_panels
    assert not point_overlaps_panel(result.point, panel, 0.22)
    assert result.sequence[:2] == ["compute_staging_point", "cursor_glide"]


def test_chaperone_clamping_keeps_point_inside_inset() -> None:
    chap = Chaperone(min_x=-1.0, max_x=1.0, min_z=-1.0, max_z=1.0, valid=True)
    point, clamped = clamp_to_chaperone(Vec3(4.0, 1.5, -4.0), chap, 0.25)
    assert clamped
    assert point.x <= 0.75 + 1e-9
    assert point.z >= -0.75 - 1e-9


def test_hmd_relative_default_is_in_front() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    chap = chaperone_from_play_area(3.0, 3.0)
    result = compute_staging_point(hmd, [], chap)
    assert result.point.z < hmd.z
    assert result.point.y < hmd.y


def test_cursor_first_sequence_explicit_xyz() -> None:
    chap = chaperone_from_play_area(2.0, 2.0)
    result = cursor_first_sequence(Vec3(0.2, 1.3, -0.7), Vec3(0, 1.6, 0), [], chap)
    assert result.reason == "explicit XYZ"
    assert result.sequence == ["cursor_glide", "spawn"]
    assert result.point.x == 0.2


def test_cursor_first_sequence_auto_stages() -> None:
    chap = chaperone_from_play_area(2.0, 2.0)
    result = cursor_first_sequence(None, Vec3(0, 1.6, 0), [], chap)
    assert "cursor_glide" in result.sequence
    assert result.sequence[-1] == "spawn"


def test_large_dashboard_keeps_neighbor_spacing() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    panel = Panel("valve.steam.gamepadui.main", Vec3(0.0, 1.48, -1.0), width_m=2.67)
    chap = chaperone_from_play_area(3.0, 3.0)
    result = compute_staging_point(hmd, [panel], chap)
    assert result.avoided_panels
    assert not point_overlaps_panel(result.point, panel, 0.22)
    offset = (result.point - panel.position).length()
    assert offset < 0.70
    assert abs(abs(result.point.x - panel.position.x) - NEIGHBOR_SPACING_M) < 0.08


def test_second_drawing_does_not_overlap_callout() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    chap = chaperone_from_play_area(3.0, 3.0)
    first = compute_staging_point(hmd, [], chap)
    callout = Panel("steam.frame.mcp.callout-1", first.point, width_m=0.45)
    second = compute_staging_point(hmd, [callout], chap)
    assert not point_overlaps_panel(second.point, callout, 0.22)
    spacing = (second.point - first.point).length()
    assert spacing > 0.35
    assert abs(spacing - NEIGHBOR_SPACING_M) < 0.08


def test_hmd_fallback_avoids_existing_callout_beside_wide_panel() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    chap = chaperone_from_play_area(3.0, 3.0)
    dash = Panel("main", Vec3(0.0, 1.48, -1.0), width_m=2.67)
    first = compute_staging_point(hmd, [dash], chap)
    callout = Panel("steam.frame.mcp.callout-1", first.point, width_m=0.45)
    second = compute_staging_point(hmd, [dash, callout], chap)
    assert not point_overlaps_panel(second.point, callout, 0.22)
    assert not point_overlaps_panel(second.point, dash, 0.22)
    spacing = (second.point - first.point).length()
    assert 0.35 < spacing < 1.05


def test_hmd_forward_is_negative_z_of_pose_matrix() -> None:
    identity = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 1.6],
        [0.0, 0.0, 1.0, 0.0],
    ]
    _right, _up, forward = hmd_axes(identity)
    assert forward.z < -0.9
    pose = {
        "position": {"x": 0.0, "y": 1.6, "z": 0.0},
        "orientation": {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0},
    }
    matrix = matrix_from_pose(pose)
    _right, _up, rebuilt = hmd_axes(matrix)
    assert rebuilt.z < -0.9


def test_consecutive_drawings_stage_side_by_side() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    chap = chaperone_from_play_area(4.0, 4.0)
    first = compute_staging_point(hmd, [], chap)
    obstacle = Panel("steam.frame.mcp.callout-1", first.point, width_m=0.45)
    second = compute_staging_point(hmd, [obstacle], chap)
    assert (second.point - first.point).length() >= 0.40
    assert abs(second.point.x - first.point.x) >= 0.35


def test_park_beside_panel_offset_from_center() -> None:
    hmd = Vec3(0.0, 1.6, 0.0)
    panel = Vec3(0.0, 1.4, -1.2)
    parked = park_beside_panel(panel, 1.4, hmd)
    assert parked.x > panel.x + 0.2
    assert (parked - panel).length() > 0.2


def test_normalize_controllers_object_and_legacy_array() -> None:
    structured = normalize_controllers(
        {
            "left": {
                "connected": True,
                "valid": True,
                "origin": {"x": 0.0, "y": 1.4, "z": 0.0},
                "direction": {"x": 0.0, "y": 0.0, "z": -1.0},
                "hit": {
                    "overlay_key": "valve.steam.gamepadui.main",
                    "point": {"x": 0.0, "y": 1.4, "z": -1.2},
                },
            }
        }
    )
    assert structured["left"]["connected"] is True
    assert structured["left"]["hit"]["overlay_key"] == "valve.steam.gamepadui.main"
    assert structured["left"]["buttons"]["grip_value"] == 0.0
    assert structured["left"]["buttons"]["grip_touched"] is False
    assert structured["left"]["tracking_result"] == 200
    assert structured["left"]["tracking_result_name"] == "Running_OK"
    assert structured["right"]["connected"] is False
    assert structured["right"]["hit"] is None
    assert structured["right"]["tracking_result"] == 1
    assert structured["right"]["tracking_result_name"] == "Uninitialized"

    analog = normalize_controllers(
        {
            "right": {
                "connected": True,
                "valid": True,
                "tracking_result": 201,
                "tracking_result_name": "Running_OutOfRange",
                "buttons": {"grip_value": 0.7, "grip_touched": True, "grip": True},
            }
        }
    )
    assert analog["right"]["buttons"]["grip_value"] == 0.7
    assert analog["right"]["buttons"]["grip_touched"] is True
    assert analog["right"]["buttons"]["grip"] is True
    assert analog["right"]["tracking_result"] == 201
    assert analog["right"]["tracking_result_name"] == "Running_OutOfRange"

    legacy = normalize_controllers(
        [
            {
                "role": "right",
                "connected": True,
                "valid": True,
                "origin": {"x": 0.3, "y": 1.5, "z": -0.2},
                "direction": {"x": 1.0, "y": 0.0, "z": 0.0},
                "hit": None,
            }
        ]
    )
    assert legacy["left"]["connected"] is False
    assert legacy["right"]["connected"] is True
    assert legacy["right"]["aim_point"]["x"] == 1.3


def test_controller_aim_point_hit_and_open_air() -> None:
    hit_point = controller_aim_point(
        {
            "connected": True,
            "valid": True,
            "hit": {"point": {"x": 0.1, "y": 1.4, "z": -1.2}},
        }
    )
    assert hit_point == Vec3(0.1, 1.4, -1.2)

    open_air = controller_aim_point(
        {
            "connected": True,
            "valid": True,
            "origin": {"x": 0.3, "y": 1.5, "z": -0.2},
            "direction": {"x": 1.0, "y": 0.0, "z": 0.0},
            "hit": None,
        }
    )
    assert open_air == Vec3(1.3, 1.5, -0.2)
    assert controller_aim_point({"connected": False, "valid": False}) is None


def test_staging_follows_hmd_look_direction() -> None:
    # 90 degree yaw: local +Z is world +X, so forward (-Z) is world -X.
    yawed = [
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 1.0, 0.0, 1.6],
        [-1.0, 0.0, 0.0, 0.0],
    ]
    chap = chaperone_from_play_area(4.0, 4.0)
    result = compute_staging_point(Vec3(0.0, 1.6, 0.0), [], chap, hmd_matrix=yawed)
    assert result.point.x < -0.5
    assert abs(result.point.z) < 0.5
