# Run Lean Beam from Docker Hub

You can compile a Lean file or inspect its proof goals with Beam on your own machine. The public `debganguly/lean-beam` images include the compiler and Beam. Releases with Mathlib also include its compiled libraries. You need Docker and the file you want to check. Pulling the image and using it locally requires no Eureka account.

## Choose your toolchain

Read your project's `lean-toolchain`. For `leanprover/lean4:v4.35.0`, choose the tag `lean-4.35.0`. If the file specifies a nightly, match the full date. These public images came from [Beam revision af3ebb9](https://github.com/leanprover/lean-beam/tree/af3ebb9e7a45ce788762ce1739c5bd0ec165c647). The table records the December 1, 2026 builds. Check [Docker Hub](https://hub.docker.com/r/debganguly/lean-beam/tags) for newer tags and platforms.

| Docker tag | Libraries available for your proof |
| --- | --- |
| `lean-4.34.1` | Lean and [Mathlib at d13f23b723b8](https://github.com/leanprover-community/mathlib4/tree/d13f23b723b8a846827a245b89c10fc7d3f11612) |
| `lean-4.35.0` | Lean and [Mathlib at 56a005855ea1](https://github.com/leanprover-community/mathlib4/tree/56a005855ea17e0b0958f73ec801ae140b0a1679) |
| `lean-4.36.0` | Lean and [Mathlib at fc4f59e577fe](https://github.com/leanprover-community/mathlib4/tree/fc4f59e577feb1a4956671bc04ac18aaaf8cd842) |
| `lean-4.37.0-rc1` | Lean and [Mathlib at 31ce06eaadf4](https://github.com/leanprover-community/mathlib4/tree/31ce06eaadf4a200c0e1407c5f10953cf606b8f8) |
| `nightly-2026-12-01` | Lean and its bundled libraries. This build omits Mathlib. |

If your file imports a specialist library such as `Physlib`, choose [the corresponding Engine environment](../environments/index.md#specialist-libraries). To compare your project's Mathlib revision with the table, [read its Lake manifest](../environments/index.md#match-an-existing-project).

## Compile a proof

Save this as `Proof.lean`. It uses Lean's standard library and runs in every image listed above. On a Mathlib image you can also run the [quickstart theorem](../setup/quickstart.md#try-it-in-the-workbench) with its `import Mathlib` header.

```lean
theorem eureka_add_zero (n : Nat) : n + 0 = n := by simp
```

```bash
IMAGE=debganguly/lean-beam:lean-4.35.0
docker pull --platform linux/amd64 "$IMAGE"
docker run --rm -i --pull never --network none --platform linux/amd64 \
  "$IMAGE" lake env lean --stdin < Proof.lean
```

A successful check exits with status 0 and prints nothing for this file. To see a failure, change the right side to `n + 1` and run the command again. Lean prints an unsolved goal and exits nonzero. This check compiles a single file against the dependencies in the image. To compare a candidate with an original statement or reject placeholders in CI, use [Engine verification](verify-in-ci.md).

These five builds provide Linux AMD64. On Apple Silicon, Docker Desktop can run them through emulation. For another tag, run `docker buildx imagetools inspect "$IMAGE"` to see its platforms. When the tag includes your architecture, omit both platform flags to let Docker choose it. [Run on macOS](../setup/docker.md#run-on-macos)

## Pin a release for CI

A version tag can move when Beam is rebuilt for the same Lean compiler. After pulling, print the registry digest and the source revisions recorded in your local image.

```bash
docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$IMAGE"
docker image inspect --format '{{json .Config.Labels}}' "$IMAGE" |
  jq '{lean: .["dev.lean.toolchain"], mathlib: .["dev.lean.mathlib.revision"], beam: .["org.opencontainers.image.revision"]}'
```

Copy the `debganguly/lean-beam@sha256:…` reference into your CI configuration as the image. The `mathlib` field is null for the core-only nightly above. For a complete command with an immutable image, see the [pinned Lean 4.35.0 example](../setup/docker.md#compile-a-file-with-the-public-lean-beam-image).

## Inspect goals with an MCP client

To ask for the goal at a cursor position, connect your client to the image's `lean-beam-mcp` server. Pull the image above first. In your client's stdio server settings, use `docker` as the command and the following arguments. Replace the host path with the absolute path to your saved `Proof.lean`. Mounting the single file keeps the container's prepared Lake workspace available.

```json
{
  "command": "docker",
  "args": [
    "run", "--rm", "-i", "--pull", "never", "--network", "none",
    "--platform", "linux/amd64",
    "--mount", "type=bind,source=/absolute/path/to/Proof.lean,target=/opt/beam-project/Proof.lean,readonly",
    "debganguly/lean-beam:lean-4.35.0", "lean-beam-mcp"
  ]
}
```

Restore the one-line theorem above before connecting. Call `beam_version` with `{}` to see the running server's `source_commit` and `bundled_lean`. Then call `lean_sync` with these arguments. Paths in tool calls refer to files inside the container.

```json
{"workspace":{"root":"/opt/beam-project"},"path":"Proof.lean"}
```

Pass the returned `version` to `lean_goals` together with the same `workspace` and `path`. For the one-line theorem, use `line: 0`, `character: 52` and `mode: "before"` to inspect the goal at `simp`. The goal has a hypothesis `n : Nat` and target `n + 0 = n`. Adding imports or blank lines changes the position. [Beam MCP tool reference](https://github.com/leanprover/lean-beam/blob/af3ebb9e7a45ce788762ce1739c5bd0ec165c647/docs/MCP.md)
