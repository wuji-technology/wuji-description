"""Allocate Hand2 cover collision bits after composing a MuJoCo scene.

Shipped beside Hand2 MJCF assets in repository, ROS, and wheel distributions.
Load with runpy.run_path, then call assign_mjcf_collision_instances(model,
root_body_names) before creating MjData. Pass all compact hand instance roots.
External collision geoms must use 1/1 masks (visual-only 0/0 is also accepted).
Custom masks, including 0/1, require scene-level integration. At most 29
compact hand instances are supported. This module needs only the stdlib.
"""
from __future__ import annotations

ALL_BITS = (1 << 31) - 1
HARDWARE_BIT = 2
MAX_INSTANCES = 29


def masks(instance_slot: int) -> dict[str, tuple[int, int]]:
    if isinstance(instance_slot, bool) or not isinstance(instance_slot, int) or not 0 <= instance_slot < MAX_INSTANCES:
        raise ValueError(f"instance_slot must be an integer in [0, {MAX_INSTANCES - 1}]")
    cover = 1 << (instance_slot + 2)
    return {"hardware": (HARDWARE_BIT, ALL_BITS ^ cover),
            "cover": (cover, ALL_BITS ^ (HARDWARE_BIT | cover))}


def assign_mjcf_collision_instances(model, root_body_names: list[str]) -> dict[str, int]:
    """Allocate compact filters for a composed scene before creating MjData.

    Pass every compact Hand2 instance root (e.g. ``robot1/r_mount``). Ordinary
    external colliders must use default 1/1 masks; custom external masks need
    their own scene-level integration. Validate all inputs before mutating.
    """
    if not root_body_names or len(root_body_names) != len(set(root_body_names)) or len(root_body_names) > MAX_INSTANCES:
        raise ValueError("provide 1..29 distinct hand instance roots")
    roots = {model.body(name).id: name for name in root_body_names}
    assigned, occupied = {}, set()
    for root_id, name in roots.items():
        members = []
        for g in range(model.ngeom):
            body = int(model.geom_bodyid[g])
            while body and body != root_id:
                body = int(model.body_parentid[body])
            if body != root_id or not (model.geom_contype[g] or model.geom_conaffinity[g]):
                continue
            if g in occupied:
                raise ValueError("hand instance roots overlap")
            c, a = int(model.geom_contype[g]), int(model.geom_conaffinity[g])
            role = None
            if c == HARDWARE_BIT:
                excluded = ALL_BITS ^ a
                if excluded >= 4 and excluded & (excluded - 1) == 0:
                    role = "hardware"
            elif c >= 4 and c & (c - 1) == 0 and a == ALL_BITS ^ (HARDWARE_BIT | c):
                role = "cover"
            if role is None:
                raise ValueError(f"{name}: collider is not a compact Hand2 group member")
            members.append((g, role)); occupied.add(g)
        if {role for _, role in members} != {"hardware", "cover"}:
            raise ValueError(f"{name}: missing hardware or cover colliders")
        assigned[name] = members
    for g in range(model.ngeom):
        if g not in occupied and (int(model.geom_contype[g]), int(model.geom_conaffinity[g])) not in ((0, 0), (1, 1)):
            raise ValueError("unlisted hand or custom external collision masks; allocation aborted")
    result = {}
    for slot, (name, members) in enumerate(assigned.items()):
        values = masks(slot)
        for g, role in members:
            model.geom_contype[g], model.geom_conaffinity[g] = values[role]
        result[name] = values['cover'][0]
    # Broad-phase body masks are compiled unions, not dynamically recomputed.
    for b in range(model.nbody):
        contype, affinity = 0, 0
        for g in range(int(model.body_geomadr[b]), int(model.body_geomadr[b] + model.body_geomnum[b])):
            contype |= int(model.geom_contype[g])
            affinity |= int(model.geom_conaffinity[g])
        model.body_contype[b] = contype
        model.body_conaffinity[b] = affinity
    return result
