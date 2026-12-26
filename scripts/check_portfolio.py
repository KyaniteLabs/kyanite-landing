"""Check the curated portfolio offline, or compare it to public GitHub metadata."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ORG = "KyaniteLabs"


def load_catalog():
    return json.loads((ROOT / "templates/portfolio.json").read_text(encoding="utf-8"))


def repositories(project):
    yield project["repository"]
    for companion in project.get("companions", []):
        yield companion if "/" in companion else f"{ORG}/{companion}"


def validate(catalog):
    errors = []
    owners = set()
    identifiers = {}
    css = (ROOT / "static/css/product-design.css").read_text()
    for project in catalog["projects"]:
        slug = project["slug"]
        names = [slug, project["name"], *project.get("aliases", [])]
        if project.get("plugin"):
            names.append(project["plugin"])
        for name in names:
            key = re.sub(r"[\W_]", "", name.casefold())
            if identifiers.setdefault(key, slug) != slug:
                errors.append(f"Conflicting project identifier {name}")
        for repo in repositories(project):
            if repo.casefold() in owners:
                errors.append(f"Duplicate repository {repo}")
            owners.add(repo.casefold())
        for key in ("design", "artwork"):
            if key not in project:
                continue
            source = project[key]
            if source.get("repository", project["repository"]) not in repositories(project):
                errors.append(f"{slug} has unrelated {key} source")
            if key == "design" or "path" in source:
                if not all(re.fullmatch("[0-9a-f]{40}", source.get(k, "")) for k in ("revision", "blob")):
                    errors.append(f"{slug} has invalid {key} provenance")
            if key == "artwork" and "local_blob" in source:
                if not re.fullmatch("[0-9a-f]{40}", source["local_blob"]):
                    errors.append(f"{slug} has invalid local artwork blob")
        if ("design" in project) != (f'[data-product="{slug}"]' in css):
            errors.append(f"{slug} design source and CSS disagree")
        if "image" in project or "artwork" in project:
            image = project.get("image", "")
            if not re.fullmatch(r"/static/brand/portfolio/[a-z0-9-]+\.(png|webp)", image):
                errors.append(f"Invalid artwork path for {slug}")
                continue
            path = ROOT / image[1:]
            if not path.is_file():
                errors.append(f"Missing artwork for {slug}")
                continue
            data = path.read_bytes()
            blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            expected_blob = project.get("artwork", {}).get("local_blob") or project.get("artwork", {}).get("blob")
            if blob != expected_blob:
                errors.append(f"Artwork differs from the source for {slug}")
            icon = project.get("icon", "")
            if not re.fullmatch(r"/static/brand/icons/[a-z0-9-]+-512\.png", icon):
                errors.append(f"Invalid 512px icon path for {slug}")
            else:
                icon_path = ROOT / icon[1:]
                if not icon_path.is_file():
                    errors.append(f"Missing 512px icon for {slug}")
                else:
                    ic_data = icon_path.read_bytes()
                    ic_blob = hashlib.sha1(f"blob {len(ic_data)}\0".encode() + ic_data).hexdigest()
                    if ic_blob != project.get("artwork", {}).get("icon_blob"):
                        errors.append(f"512px icon differs from pinned blob for {slug}")
    for name in catalog["excluded"]:
        repo = f"{ORG}/{name}".casefold()
        if repo in owners:
            errors.append(f"Excluded repository listed as a product or companion: {name}")
        owners.add(repo)
    ids = catalog["repository_ids"]
    if len(set(ids.values())) != len(ids):
        errors.append("Duplicate GitHub repository ID")
    org_repos = {repo for repo in owners if repo.startswith(ORG.casefold() + "/")}
    registered = {f"{ORG}/{name}".casefold() for name in ids}
    for repo in sorted(registered ^ org_repos):
        errors.append(f"Repository classification and ID inventory disagree for {repo}")
    return errors


def gh(*args):
    result = subprocess.run(["gh", "api", "--hostname", "github.com", *args],
                            capture_output=True, timeout=60, check=True)
    return json.loads(result.stdout)


def inventory_changes(catalog, pages):
    public = {repo["id"]: repo for page in pages for repo in page
              if repo["visibility"] == "public" and not repo["private"]}
    errors = []
    for name, repo_id in catalog["repository_ids"].items():
        repo = public.pop(repo_id, None)
        if not repo:
            errors.append(f"No longer in public inventory: {name}")
        elif repo["name"] != name:
            errors.append(f"Renamed {name} to {repo['name']}")
        elif name not in catalog["excluded"] and (repo["archived"] or repo["fork"]):
            errors.append(f"Review archived repository or fork: {name}")
    errors.extend(f"Unclassified public repository: {repo['name']}" for repo in public.values())
    return errors


def source_changes(catalog, api=gh):
    # Request only reviewed public paths. Aliases in this GraphQL query are local indices.
    queries = []
    expected = []
    for project in catalog["projects"]:
        if not project["repository"].startswith(ORG + "/"):
            continue
        fields = {"latestRelease": project.get("release") or project.get("ignored_release")}
        for key in ("artwork", "design"):
            if key in project and "path" in project[key]:
                source = project[key]
                fields[key] = source
        by_repo = {project["repository"]: {}}
        for key, value in fields.items():
            repo = project["repository"] if key == "latestRelease" else value.get("repository", project["repository"])
            by_repo.setdefault(repo, {})[key] = value
        for repo, checks in by_repo.items():
            alias = f"r{len(queries)}"
            parts = ["visibility", "nameWithOwner"]
            for key, value in checks.items():
                if key == "latestRelease":
                    parts.append("latestRelease { tagName }")
                else:
                    expr = json.dumps("HEAD:" + value["path"])
                    parts.append(f"{key}: object(expression: {expr}) {{ oid }}")
            name = json.dumps(repo.split("/")[1])
            queries.append(f'{alias}: repository(owner: "{ORG}", name: {name}) {{ {" ".join(parts)} }}')
            expected.append((alias, repo, checks))
    result = api("graphql", "-f", "query=query { " + " ".join(queries) + " }")["data"]
    errors = []
    for alias, repo, checks in expected:
        row = result.get(alias)
        if not row or row["visibility"] != "PUBLIC" or row["nameWithOwner"] != repo:
            errors.append(f"Cannot confirm public source {repo}")
            continue
        for field, value in checks.items():
            obj = row.get(field) or {}
            if field == "latestRelease":
                if obj.get("tagName") != value:
                    errors.append(f"Release changed for {repo}")
            elif obj.get("oid") != value["blob"]:
                errors.append(f"Review changed {field} for {repo} at {value['path']}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github", action="store_true", help="Check public inventory and sources using gh")
    args = parser.parse_args()
    catalog = load_catalog()
    errors = validate(catalog)
    if args.github and not errors:
        try:
            pages = gh(f"orgs/{ORG}/repos?type=public&per_page=100", "--paginate", "--slurp")
            errors = inventory_changes(catalog, pages)
            if not errors:
                errors = source_changes(catalog)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            parser.exit(2, "Could not verify GitHub. Check gh access and API availability.\n")
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    mode = "GitHub and local" if args.github else "Local"
    print(f"{mode} checks passed for {len(catalog['projects'])} projects.")


if __name__ == "__main__":
    main()
