# Run locally with Docker

An Engine image contains the proof worker, compiler, and compiled libraries. Choose this route to keep source files on your own computer, run checks offline, or pin the exact worker used by a CI job. You need Docker and pull access to the private `debganguly/eureka-engine` repository. The hosted service and Docker Hub have separate credentials. If you only need the Lean compiler and Mathlib, you can [use the public Lean Beam image](#compile-a-file-with-the-public-lean-beam-image).

To give a script, CI runner or team an HTTP endpoint backed by these same images, follow [Self-host Eureka Engine with Docker workers](installation.md). The gateway serves its own documentation and accepts credentials you manage.

## Pull the matching worker

Sign in to Docker Hub with an account that has pull access:

```bash
docker login
```

Run this first check from a terminal. It downloads the pinned image for [Lean 4.35.0 with Mathlib](../environments/lean-4.35.0.md#pull-the-worker), then sends a proof to the worker over stdin. After the pull completes, you can run proofs offline.

```bash
IMAGE=debganguly/eureka-engine@sha256:4c841d0e0d5a478708aef0ab889f2bedf00b3468bfb626a1cc352349e349902f
docker pull --platform linux/amd64 "$IMAGE"
printf '%s\n' '{"id":"local-1","tool":"check","args":{"content":"import Mathlib\nexample : 2 + 2 = 4 := by decide"}}' |
  docker run --rm -i --network none --pull never --platform linux/amd64 "$IMAGE"
```

Look for the ready event followed by a reply with `id` equal to `local-1`, `result.okay` true and an empty `result.failed_declarations` list. To use another toolchain, copy the `IMAGE` assignment and pull command from [its environment page](../environments/index.md). A pull denied by Docker Hub usually means your signed-in account needs repository access. You can also run the same proof through the [hosted API](quickstart.md).

## Plan for the download

Find your compiler or library in the [environment directory](../environments/index.md). Its download size is the sum of the compressed layers for the listed platform and pinned digest. Docker reuses layers it already has, so a second pull can transfer less. The image also needs space for its unpacked filesystem.

After pulling, run `docker system df -v` to see what your Docker installation stores. The image table reports shared and unique space. If you use Docker Desktop, allow enough room in its Linux disk image for the worker you choose. [Docker disk usage](https://docs.docker.com/reference/cli/docker/system/df/) · [Docker image pulls](https://docs.docker.com/reference/cli/docker/image/pull/)

## Run on macOS

Install [Docker Desktop for your Mac](https://docs.docker.com/desktop/setup/install/mac-install/). The worker runs Linux inside Docker Desktop. Use the platform recorded on your [environment page](../environments/index.md).

| Mac processor | Running the pinned worker |
| --- | --- |
| Intel | Use the `linux/amd64` image. |
| Apple Silicon | Use `linux/arm64` when the image includes it. For an AMD64-only snapshot such as the one above, keep `--platform linux/amd64` on both the pull and run commands so Docker Desktop uses emulation. |

If Docker reports a missing platform, run `docker buildx imagetools inspect "$IMAGE"` to see which platforms that exact digest includes. [Docker multi-platform images](https://docs.docker.com/build/building/multi-platform/)

## Check a file offline

Save the example on the environment page as `Proof.lean`. In the shell where you set `IMAGE`, use jq to quote the file as JSON and send it on standard input:

```bash
jq -nc --rawfile proof Proof.lean '{id:"local-1",tool:"check",args:{content:$proof}}' |
  docker run --rm -i --pull never --network none --platform linux/amd64 "$IMAGE"
```

The worker first emits a JSON line with `"event":"ready"` and its environment name. The next line has `"id":"local-1"` and a `result` object. A complete proof in this example has `result.okay` true and `result.failed_declarations` empty. Large libraries can take time to load before the ready event.

## Check several files

Keep one worker running and write one compact JSON object per line to its stdin. Give each request its own `id` and read the reply with that ID. The worker imports the libraries once and exits when stdin closes. The image selects the environment. With the [HTTP API](quickstart.md), send `environment` and the tool arguments in the request body instead.

To expose an authenticated HTTP endpoint for a team, see [Host the gateway](installation.md#host-the-gateway). For API options that run inside the gateway, including the optional Comparator, use the gateway interface.

## Compile a file with the public Lean Beam image

Anyone can pull `debganguly/lean-beam`. This example runs the Lean compiler on the [quickstart theorem](quickstart.md#try-it-in-the-workbench) using Beam's prepared Lean 4.35.0 and Mathlib workspace. Save the theorem as `Proof.lean`, then run:

```bash
BEAM_IMAGE=debganguly/lean-beam@sha256:6ee47f108562f2d919ba669ad6eb24ad065c5a3d05a1b164a5832798be7d65a8
docker pull --platform linux/amd64 "$BEAM_IMAGE"
docker run --rm -i --pull never --network none --platform linux/amd64 \
  "$BEAM_IMAGE" lake env lean --stdin < Proof.lean
```

The quickstart theorem exits successfully with no output. A type error prints the Lean diagnostic and exits nonzero. Lean accepts `sorry` with a warning. If the job must verify a candidate against a fixed statement, use [Engine's verification guide](../guides/verify-in-ci.md).

This pinned Beam image has a Linux AMD64 build. To choose a stable, release-candidate or nightly image, see [Run Lean Beam from Docker Hub](../guides/lean-beam.md#choose-your-toolchain). You can also [inspect goals with an MCP client](../guides/lean-beam.md#inspect-goals-with-an-mcp-client) using the same image.
