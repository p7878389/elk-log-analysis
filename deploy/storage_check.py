"""Read Docker metadata only. Called before Compose creates project volumes."""
import json
import sys


def choose(volumes, containers):
    projects = set()
    roles = ("elk-data", "elk-repos")
    for name, project, role in volumes:
        if not name.endswith(("_elk-data", "_elk-repos")):
            continue
        if role not in roles or not project or name != project + "_" + role:
            raise ValueError("无法确认卷归属: " + name)
        projects.add(project)
    projects.update(project for project, mounts in containers)
    if not projects:
        return ""
    if len(projects) != 1:
        raise ValueError("存在多个历史项目: " + ", ".join(sorted(projects)))
    project = projects.pop()
    expected = {project + "_" + role for role in roles}
    if not expected.issubset({name for name, _, _ in volumes}):
        raise ValueError("历史卷不完整，需要核对: " + ", ".join(sorted(expected)))
    for _, mounts in containers:
        actual = {m["Destination"]: m.get("Name") for m in mounts if m["Type"] == "volume"}
        if actual.get("/data") != project + "_elk-data" or actual.get("/repos") != project + "_elk-repos":
            raise ValueError("历史容器挂载不一致: " + str([(m["Destination"], m.get("Source")) for m in mounts]))
    return "" if project == "elk-mcp" else project


if __name__ == "__main__":
    volumes, containers = [], []
    for line in sys.stdin:
        fields = line.strip().split("|", 3)
        if fields[0] == "v":
            volumes.append(tuple(fields[1:]))
        elif fields[0] == "c":
            containers.append((fields[1], json.loads(fields[2])))
    try:
        selected = choose(volumes, containers)
        if selected:
            print(selected)
    except ValueError as exc:
        sys.exit(str(exc) + "。请明确设置 COMPOSE_PROJECT_NAME 或两侧存储路径。")
