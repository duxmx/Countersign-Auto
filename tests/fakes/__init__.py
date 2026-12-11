"""In-memory emulators of the services the live connectors call.

Written from each service's public API documentation, for tests only. They
check what a request looks like (method, path, auth, body shape) and can be
told to fail in chosen ways. They share any misreading of the documentation
with the connectors, which is why the connectors are labelled untested live.
"""
