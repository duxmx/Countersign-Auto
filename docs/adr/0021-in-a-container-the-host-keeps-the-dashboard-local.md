# ADR-0021: In a container, the host keeps the dashboard local

- **Status:** Accepted
- **Date:** 2026-12-16
- **Traces to:** JD-R5, JD-R6

## Context

The dashboard is served over plain HTTP, so its session cookie is not
marked `Secure`, and `countersign web` listens on 127.0.0.1 with no option
to listen elsewhere (ADR-0015). That rule is what keeps it off the
network.

A container breaks the rule's mechanism without breaking its purpose.
Inside a container, 127.0.0.1 is the container's own loopback. A port
published by the host arrives on another interface, so a dashboard
listening on the container's loopback cannot be reached at all, and the
project could not be run as a container, the usual way to hand someone a
service to try.

## Decision

1. `countersign web --container` listens on every interface of the
   container. Without the flag nothing changes: 127.0.0.1, and no option
   to name a host.
2. The host keeps it local. `compose.yaml` publishes the port as
   `127.0.0.1:8000:8000`, the host's loopback only.
3. The dashboard answers only to `localhost` and `127.0.0.1` on its port,
   with or without the flag. A request that names the machine by its
   network address is refused before the application sees it.
4. The image runs as a user that is not root, on a read-only file system
   with one writable volume for the database, with every Linux capability
   dropped, and installs its dependencies from `requirements.lock` with
   hashes required.

## Consequences

Someone can run the demo with one command and no Python. ADR-0015's rule
now has two parts that must both hold in a container: the flag inside, and
the loopback publish outside. Publishing the port on every interface of
the host by hand would put a plain-HTTP dashboard on the network; point 3
refuses requests that address it by anything but its two names, which
stops a casual visitor but not someone who sets the `Host` header
deliberately. Sessions and keys still guard every page.

## Enforced by

- `test_web_in_a_container_listens_inside_it_and_still_answers_only_to_its_names`,
  `test_web_takes_a_port_but_not_a_host`,
  `test_web_answers_only_to_its_own_names` (`tests/test_cli.py`).
- `test_the_lock_file_pins_every_runtime_dependency` (`tests/test_cli.py`).
- The `container` job in `.github/workflows/ci.yml` builds the image,
  starts it as `compose.yaml` does, and checks that the health endpoint
  and the sign-in page answer and that the demo keys were printed.

## Known gaps

- No HTTPS, as before. The container is for trying the project on one
  machine, not for serving it.
- The image has not been scanned for vulnerabilities in its base layers.
- I have not run the container on my own machine, which has no Docker;
  it is built and started only in CI.
