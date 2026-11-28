"""Build protobuf FileDescriptorSets from canonical RPC models (SIM-4.4).

The builder lives in :mod:`app.canonical_proto_descriptors` since PFX-9.8 (#7326): REST needs the
same descriptors for the protobuf-plugin pacts it generates from gRPC captures. This module keeps
the mock's import path.
"""

from __future__ import annotations

from app.canonical_proto_descriptors import build_descriptor_set, service_full_names

__all__ = ["build_descriptor_set", "service_full_names"]
