"""Pull the selected workers and prepare a local gateway catalog and token."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def prepare(state, names):
    catalog = json.loads((ROOT / "environments.json").read_text())
    environments = {entry["name"]: entry for entry in catalog["environments"]}
    releases = json.loads((ROOT / "docs/image-releases.json").read_text())
    selected = []
    for name in dict.fromkeys(names):
        if name not in environments or name not in releases:
            raise ValueError(f"No pinned worker for {name}. See docs/environments/index.md.")
        release = releases[name]
        image = "debganguly/eureka-engine@" + release["index_digest"]
        selected.append({**environments[name], "image": image, "warm": 0})

    for entry in selected:
        platforms = releases[entry["name"]]["platforms"]
        platform = ["--platform", platforms[0]] if len(platforms) == 1 else []
        print(f"Pulling {entry['name']} ({', '.join(platforms)})", flush=True)
        subprocess.run(["docker", "pull", *platform, entry["image"]], check=True)

    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = state / "admin.token"
    try:
        fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if not token.read_text().strip():
            raise ValueError(f"The existing token file {token} is empty.")
    else:
        with os.fdopen(fd, "w") as output:
            output.write(secrets.token_hex(32) + "\n")

    with tempfile.NamedTemporaryFile(mode="w", dir=state, delete=False) as output:
        temp = Path(output.name)
        try:
            json.dump({"environments": selected}, output, indent=2)
            output.write("\n")
            output.flush()
            temp.replace(state / "environments.json")
        finally:
            temp.unlink(missing_ok=True)
    print(f"Prepared {len(selected)} environment(s) in {state}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("environment", nargs="+", help="Engine environment ID")
    args = parser.parse_args()
    try:
        prepare(args.state_dir, args.environment)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
