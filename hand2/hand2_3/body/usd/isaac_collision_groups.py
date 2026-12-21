"""Adapt exported Hand2 USD groups after GridCloner.filter_collisions.

Call before physics initialization/reset, on ordinary hand references with
replicate_physics=False. This helper does not initialize PhysX or validate a
running simulation. It depends only on the USD Python bindings and stdlib.
"""


def configure_isaac_env_collision_groups(
    stage, *, physics_scene_path, collision_root_path, env_paths, global_paths=()
):
    """Combine standard GridCloner and Hand2 filters using one group per collider.

    Preserve hardware FilteredPairs and model layers. Validate every group and
    collider before writing stage-local relationship overrides. Repeated calls
    with the same configuration are idempotent. Unknown scene filtering is an
    error, rather than silently changing third-party collision policy.
    """
    from pxr import Sdf, Usd, UsdPhysics

    def paths(values):
        result = [Sdf.Path(str(v)) for v in values]
        if len(set(result)) != len(result):
            raise ValueError('duplicate collision scope paths')
        for path in result:
            if not path.IsAbsolutePath() or not path.IsPrimPath() or path == Sdf.Path('/'):
                raise ValueError(f'expected absolute prim path: {path}')
            if not stage.GetPrimAtPath(path):
                raise ValueError(f'missing collision scope: {path}')
        return result

    envs, globals_ = paths(env_paths), paths(global_paths)
    if not envs:
        raise ValueError('env_paths must not be empty')
    scopes = envs + globals_
    for i, a in enumerate(scopes):
        for b in scopes[i + 1:]:
            if a.HasPrefix(b) or b.HasPrefix(a):
                raise ValueError('environment/global scopes must be disjoint')
    scene = stage.GetPrimAtPath(physics_scene_path)
    if not scene or not scene.IsA(UsdPhysics.Scene):
        raise ValueError('missing physics scene')
    if scene.GetAttribute('physxScene:invertCollisionGroupFilter').Get() is not True:
        raise ValueError('call GridCloner.filter_collisions before this helper')
    base = Sdf.Path(str(collision_root_path))
    groups = {p.GetPath(): UsdPhysics.CollisionGroup(p) for p in
              Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies())
              if p.IsA(UsdPhysics.CollisionGroup)}
    if any(g.GetPrim().IsInstanceProxy() for g in groups.values()):
        raise ValueError('whole-hand instanceable roots are unsupported')
    env_groups = [base.AppendChild(f'group{i}') for i in range(len(envs))]
    global_group = base.AppendChild('global_group') if globals_ else None
    cloner_groups = set(env_groups) | ({global_group} if global_group else set())
    if not cloner_groups <= groups.keys():
        raise ValueError('missing expected GridCloner groups')
    hand_groups = set(groups) - cloner_groups
    hands = {}
    for path in hand_groups:
        if path.name not in ('hardware', 'cover') or path.GetParentPath().name != 'collision_groups':
            raise ValueError(f'unsupported collision group: {path}')
        root = path.GetParentPath().GetParentPath()
        owners = [i for i, env in enumerate(envs) if root.HasPrefix(env) and root != env]
        if len(owners) != 1:
            raise ValueError(f'hand group outside an environment: {path}')
        hands.setdefault(root, owners[0])
    for root in hands:
        if not {root.AppendPath('collision_groups/hardware'), root.AppendPath('collision_groups/cover')} <= hand_groups:
            raise ValueError(f'incomplete hardware/cover groups: {root}')
    if not hands:
        raise ValueError('no exported hand groups found')
    roots = list(hands)
    if any(a != b and a.HasPrefix(b) for a in roots for b in roots):
        raise ValueError('nested hand roots are unsupported')

    initial, final, exclusions = {}, {}, {}
    for i, path in enumerate(env_groups):
        local = {path} | {g for g in hand_groups if g.GetParentPath().GetParentPath() in hands
                         and hands[g.GetParentPath().GetParentPath()] == i}
        initial[path] = {path} | ({global_group} if global_group else set())
        final[path] = local | ({global_group} if global_group else set())
        exclusions[path] = {r for r, owner in hands.items() if owner == i}
        for root, owner in hands.items():
            if owner != i:
                continue
            h, c = root.AppendPath('collision_groups/hardware'), root.AppendPath('collision_groups/cover')
            initial[h], initial[c] = {c}, {h, c}
            final[h] = (local - initial[h]) | ({global_group} if global_group else set())
            final[c] = (local - initial[c]) | ({global_group} if global_group else set())
            exclusions[h] = exclusions[c] = set()
    if global_group:
        initial[global_group] = set(env_groups) | {global_group}
        final[global_group] = set(groups)
        exclusions[global_group] = set()

    current_initial, current_final = True, True
    for path, group in groups.items():
        coll = group.GetCollidersCollectionAPI()
        if coll.GetExpansionRuleAttr().Get() != 'expandPrims' or coll.GetIncludeRootAttr().Get():
            raise ValueError(f'unsupported collection expansion: {path}')
        if group.GetInvertFilteredGroupsAttr().Get() or group.GetMergeGroupNameAttr().HasAuthoredValueOpinion():
            raise ValueError(f'unsupported group inversion or merging: {path}')
        includes = set(coll.GetIncludesRel().GetTargets())
        if path in env_groups:
            expected_includes = {envs[env_groups.index(path)]}
        elif path == global_group:
            expected_includes = set(globals_)
        else:
            root = path.GetParentPath().GetParentPath()
            if not includes or any(not p.HasPrefix(root) or p == root or not stage.GetPrimAtPath(p) for p in includes):
                raise ValueError(f'unsupported hand membership: {path}')
            expected_includes = includes
        if includes != expected_includes:
            raise ValueError(f'nonstandard GridCloner membership: {path}')
        targets = set(group.GetFilteredGroupsRel().GetTargets())
        excluded = set(coll.GetExcludesRel().GetTargets())
        current_initial &= targets == initial[path] and not excluded
        current_final &= targets == final[path] and excluded == exclusions[path]
    if not (current_initial or current_final):
        raise ValueError('unsupported or partially adapted collision policy')

    # Validate intended final memberships without mutating either stage or files.
    queries = {p: g.GetCollidersCollectionAPI().ComputeMembershipQuery() for p, g in groups.items()}
    for prim in Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies()):
        if not prim.HasAPI(UsdPhysics.CollisionAPI):
            continue
        p = prim.GetPath()
        membership = [g for g, q in queries.items() if q.IsPathIncluded(p)
                      and not any(p.HasPrefix(r) for r in exclusions[g])]
        if len(membership) != 1:
            raise ValueError(f'collider requires exactly one final group: {p}: {membership}')

    # A scene-root override preserves referenced asset layers and hardware pairs.
    with Usd.EditContext(stage, Usd.EditTarget(stage.GetRootLayer())):
        for path, group in groups.items():
            group.GetFilteredGroupsRel().SetTargets(sorted(final[path]))
            group.GetCollidersCollectionAPI().CreateExcludesRel().SetTargets(sorted(exclusions[path]))
    return {'environments': len(envs), 'hands': len(hands), 'groups': len(groups)}
