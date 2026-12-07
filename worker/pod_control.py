"""PodControl: the ONLY way the lifecycle manager (worker/pod_lifecycle.py) talks to RunPod's control plane (read a Pod, start the SAME Pod, stop it).
There is deliberately NO create, terminate, restart or delete operation in this interface: the manager can never make a replacement Pod or destroy one (owner decision 2026-12-04).

`RunPodRestControl` is the real client. It has NEVER started or stopped anything. Written from RunPod's current docs (read 2026-12-04, second-hand): base https://api.runpod.io/v2 (REST v1 at
rest.runpod.io no longer exists: that host does not resolve), `Authorization: Bearer <key>`, one Pod `GET /pods/{id}` (path inferred: the docs show no GET-by-id example; an unauthenticated probe answers
401, so the route exists), state changes `POST /pods/{id}/action` with {"action": "start"|"stop"} (the docs also list "restart" and "terminate": this client has no method that sends them). Start/stop
need the key scope `pods:write`. Pod fields (docs example): status (PROVISIONING|STARTING|RUNNING|EXITED|ERROR|TERMINATED), ssh.direct.{host,port} (the published 22/tcp), runtime.ports[], cost (USD/hour),
gpu.{id,count}, mounts.persistent.{size,path}, disk. Every field is parsed defensively; paths and bodies are configurable (`ops`). All tests use `FakeRunPod` (worker/tests/fake_pod_control.py) or an
injected transport: no test and no import touches the network.
The key is read from the environment variable named by `key_env` (default RUNPOD_API_KEY) only when a request is made. It is never logged, never put in an exception, never in repr()."""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

DEFAULT_BASE_URL = "https://api.runpod.io/v2"
RUNNING, STOPPED_STATUS = "RUNNING", "EXITED"       # RunPod's Pod status values (second-hand)


class PodControlError(Exception):
    """Generic control-plane failure (text never contains the key, the URL or a response body)."""
    kind = "error"


class PodControlAuthError(PodControlError):
    kind = "auth"          # 401 / 403: the key is missing, wrong or lacks the scope. Never retried in a loop.


class PodCapacityError(PodControlError):
    kind = "capacity"      # the stopped Pod's GPU is taken ("zero GPU Pod") or a concurrency limit applies: a start may succeed later


class PodNotFoundError(PodControlError):
    kind = "not_found"


@dataclass(frozen=True)
class PodInfo:
    pod_id: str
    status: str                       # RunPod status: PROVISIONING | STARTING | RUNNING | EXITED | ERROR | TERMINATED
    host: Optional[str] = None        # public IP of the exposed TCP port 22 when running
    ssh_port: Optional[int] = None    # the public port mapped to 22
    cost_per_hr: Optional[float] = None
    gpu_name: Optional[str] = None
    gpu_count: Optional[int] = None
    volume_gb: Optional[int] = None
    volume_mount_path: Optional[str] = None
    network_volume_id: Optional[str] = None           # the FIRST attached Network Volume (docs: mounts.network[]); the manager requires exactly one, equal to its policy
    network_mount_path: Optional[str] = None
    network_mounts: Tuple[Tuple[str, str], ...] = ()  # every attached Network Volume as (volume id, mount path); a malformed entry keeps an empty path so the path check fails
    # Identity facts for the manager's strict checks (worker/pod_lifecycle.py identity_checks). None = NOT READABLE from the Pod record: a configured check then FAILS CLOSED, it is never skipped.
    # The exact RunPod field NAMES for these four are UNVERIFIED (no read-only look at a real record has listed them); parse_pod tries the documented/likely names only, see CANDIDATES below.
    gpu_id: Optional[str] = None
    datacenter: Optional[str] = None
    cloud: Optional[str] = None                       # SECURE | COMMUNITY
    image: Optional[str] = None                       # the image reference as RunPod shows it (public repository path, tag and digest; never a credential)
    image_digest: Optional[str] = None                # 'sha256:<64 hex>', lower case
    boot_id: Optional[str] = None                     # PROVIDER boot identity (the time of the Pod's last start, as the record shows it). Read from `lastStartedAt`, else the observed `startedAt` (see BOOT_CANDIDATES; same-Pod restart behaviour UNVERIFIED): None = not readable = NOT READY.

    @property
    def running(self) -> bool:
        return self.status == RUNNING

    @property
    def stopped(self) -> bool:
        return self.status == STOPPED_STATUS


class PodControl(ABC):
    @abstractmethod
    def get(self, pod_id: str) -> PodInfo: ...
    @abstractmethod
    def start(self, pod_id: str) -> None:
        """Resume the SAME Pod (never creates one). May raise PodCapacityError / PodControlAuthError / PodControlError."""
    @abstractmethod
    def stop(self, pod_id: str) -> None:
        """Stop (never terminate) the Pod. The Pod's volume disk is kept by RunPod; a network volume is untouched."""


Transport = Callable[[str, str, Optional[bytes], Dict[str, str], float], Tuple[int, bytes]]


def urllib_transport(method: str, url: str, body: Optional[bytes], headers: Dict[str, str], timeout: float) -> Tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (fixed https base URL)
            return r.status, r.read(1 << 20)
    except urllib.error.HTTPError as e:
        return e.code, e.read(1 << 16)
    except (urllib.error.URLError, OSError, TimeoutError):
        raise PodControlError("the RunPod control plane could not be reached")


def _num(v, kind):
    try:
        return kind(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _sub(o: dict, k: str) -> dict:
    return o.get(k) if isinstance(o.get(k), dict) else {}


# The ONLY record field names tried for each identity fact (first non-empty string wins). A preference list (`dataCenterIds`) or a country (`location`) is NOT a fact and is not read.
CANDIDATES = {
    "datacenter": ("dataCenterId", "dataCenter", "datacenterId", "machine.dataCenterId", "machine.dataCenter"),
    "cloud": ("cloud", "cloudType", "machine.cloud"),
    "image": ("image", "imageName", "container.image"),
    "image_digest": ("imageDigest", "image_digest"),
}
DIGEST_RE = re.compile(r"sha256:[0-9a-fA-F]{64}")
# Field names tried for the provider boot identity, in this order (the first one that holds a valid value wins). OBSERVED 2026-12-07 on two real Pod records (RunPod REST v2): the record has `startedAt`
# (equal to `createdAt` for a fresh Pod, and equal to the Pod's real start within about 2 s) and NO `lastStartedAt`; `lastStartedAt` is kept first as the documented name. `createdAt` and
# `runtime.uptime` are deliberately NOT candidates (the first is probably constant across restarts, the second changes every second). STILL UNVERIFIED: that `startedAt` changes when the SAME Pod is
# restarted (a same-Pod restart has not been seen). Nothing treats the value as trustworthy until the owner sets provider_boot_id_verified in the policy; a missing or invalid value stays None = NOT READY.
BOOT_CANDIDATES = ("lastStartedAt", "startedAt")
BOOT_RE = re.compile(r"^[A-Za-z0-9:._+-]{4,64}$")


def _boot_id(d: dict) -> Optional[str]:
    for p in BOOT_CANDIDATES:
        v = _dig(d, p)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = repr(v)
        if isinstance(v, str) and BOOT_RE.fullmatch(v.strip()):
            return v.strip()
    return None


def _dig(d: dict, path: str):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _first_str(d: dict, paths) -> Optional[str]:
    for p in paths:
        v = _dig(d, p)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _identity_facts(d: dict) -> Dict[str, Optional[str]]:
    dc = _first_str(d, CANDIDATES["datacenter"])
    cloud = _first_str(d, CANDIDATES["cloud"])
    if cloud is None and isinstance(d.get("secureCloud"), bool):
        cloud = "SECURE" if d["secureCloud"] else "COMMUNITY"
    image = _first_str(d, CANDIDATES["image"])
    m = DIGEST_RE.search(image or "")
    digest = m.group(0).lower() if m else None
    if digest is None:
        v = _first_str(d, CANDIDATES["image_digest"])
        if v:
            v = v.lower() if v.lower().startswith("sha256:") else "sha256:" + v.lower()
            digest = v if DIGEST_RE.fullmatch(v) else None
    return {"datacenter": dc.upper() if dc else None, "cloud": cloud.upper() if cloud else None, "image": image, "image_digest": digest}


# What the field listing may show. NAMES of the fixed Pod-record schema only. It never shows a name that somebody typed or that carries data: the keys of free-form maps (environment variables,
# port maps, labels...) collapse to a placeholder, a name that looks secret-bearing becomes `<redacted-name>`, and a name that is not a plain identifier becomes `<other-name>`. Values are never read.
FREEFORM_KEYS = frozenset(("env", "environment", "envvars", "envvariables", "ports", "portmappings", "labels", "tags", "metadata", "annotations", "headers", "options", "extra", "dockerargs"))
SENSITIVE_NAME_RE = re.compile(r"(key|token|secret|passw|credential|auth|cert)", re.IGNORECASE)
PLAIN_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")


def field_names(d, prefix: str = "", depth: int = 3) -> List[str]:
    """Key PATHS of a Pod record (for the owner's read-only field check): safe names only, never a value. Lists are shown as `name[]`, collapsed free-form maps as `name.{}`."""
    out: List[str] = []
    if depth < 0 or not isinstance(d, dict):
        return out
    used = set()
    for k in sorted(d, key=str):
        ks = str(k)
        ph = "<redacted-name>" if SENSITIVE_NAME_RE.search(ks) else (None if PLAIN_NAME_RE.fullmatch(ks) else "<other-name>")
        if ph:
            if ph not in used:                                       # one placeholder per level; the name itself is never printed
                used.add(ph); out.append((prefix + "." if prefix else "") + ph)
            continue
        p = (prefix + "." if prefix else "") + ks
        out.append(p)
        v = d[k]
        if ks.lower() in FREEFORM_KEYS:
            if isinstance(v, dict):
                out.append(p + ".{}")
            elif isinstance(v, list):
                out.append(p + "[]")
            continue
        if isinstance(v, dict):
            out += field_names(v, p, depth - 1)
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            out += field_names(v[0], p + "[]", depth - 1)
    return out


def _net_mounts(d: dict) -> Tuple[Tuple[str, str], ...]:
    """Attached Network Volumes. RunPod v2 docs: `mounts.network` is an array of {volumeId, path} (up to 4). Defensive: a single object, `id` instead of `volumeId`, and the older top-level
    `networkVolumeId`/`networkVolume` + `volumeMountPath` shapes are read too. An entry without a usable id is ignored; one without a path keeps path ''."""
    net = _sub(d, "mounts").get("network")
    out = []
    for it in (net if isinstance(net, list) else ([net] if isinstance(net, dict) else [])):
        if isinstance(it, dict):
            vid = it.get("volumeId") if isinstance(it.get("volumeId"), str) else it.get("id")
            if isinstance(vid, str) and vid:
                out.append((vid, it.get("path") if isinstance(it.get("path"), str) else ""))
    if not out:
        vid = d.get("networkVolumeId") if isinstance(d.get("networkVolumeId"), str) else _sub(d, "networkVolume").get("id")
        if isinstance(vid, str) and vid:
            out.append((vid, d.get("volumeMountPath") if isinstance(d.get("volumeMountPath"), str) else ""))
    return tuple(out)


def parse_pod(d: dict, pod_id: str) -> PodInfo:
    if "id" not in d and isinstance(d.get("pod"), dict):         # tolerate a wrapped answer
        d = d["pod"]
    direct = _sub(_sub(d, "ssh"), "direct"); host = direct.get("host"); port = _num(direct.get("port"), int)
    if not host or not port:                                     # fall back to the runtime port list: the public side of private port 22
        ports = _sub(d, "runtime").get("ports")
        for pt in (ports if isinstance(ports, list) else []):
            if isinstance(pt, dict) and _num(pt.get("private"), int) == 22 and pt.get("ip") and _num(pt.get("public"), int):
                host, port = pt.get("ip"), _num(pt.get("public"), int); break
    gpu = _sub(d, "gpu"); persistent = _sub(_sub(d, "mounts"), "persistent")
    gname = gpu.get("displayName") if isinstance(gpu.get("displayName"), str) else (gpu.get("id") if isinstance(gpu.get("id"), str) else None)
    vol = _num(persistent.get("size", d.get("volumeInGb")), int)
    nets = _net_mounts(d)
    if vol is None and isinstance(d.get("mounts"), dict) and not persistent and not nets:      # `mounts` with no persistent entry and no network volume: nothing persistent is attached (observed 2026-12-04)
        vol = 0
    mount = persistent.get("path") if isinstance(persistent.get("path"), str) else (d.get("volumeMountPath") if isinstance(d.get("volumeMountPath"), str) else None)
    return PodInfo(pod_id=str(d.get("id") or pod_id), status=str(d.get("status") or d.get("desiredStatus") or "UNKNOWN").upper(),
                   host=host if isinstance(host, str) and host else None, ssh_port=port, cost_per_hr=_num(d.get("cost", d.get("costPerHr")), float), gpu_name=gname,
                   gpu_count=_num(gpu.get("count"), int), volume_gb=vol, volume_mount_path=mount,
                   network_volume_id=nets[0][0] if nets else None, network_mount_path=nets[0][1] if nets else None, network_mounts=nets,
                   gpu_id=gpu.get("id") if isinstance(gpu.get("id"), str) else None, boot_id=_boot_id(d), **_identity_facts(d))


class RunPodRestControl(PodControl):
    def __init__(self, key_env: str = "RUNPOD_API_KEY", base_url: str = DEFAULT_BASE_URL, transport: Transport = urllib_transport, timeout_s: float = 20.0,
                 environ=None, ops: Optional[Dict] = None) -> None:
        if not base_url.startswith("https://") and not base_url.startswith("http://127.0.0.1"):
            raise ValueError("the RunPod base URL must be https")
        self._key_env, self.base_url, self._tx, self.timeout_s = key_env, base_url.rstrip("/"), transport, timeout_s
        self._environ = os.environ if environ is None else environ
        self.ops = {"get": ("GET", "/pods/{id}", None), "start": ("POST", "/pods/{id}/action", {"action": "start"}), "stop": ("POST", "/pods/{id}/action", {"action": "stop"}), **(ops or {})}

    def __repr__(self) -> str:          # never shows the key
        return "RunPodRestControl(base_url=%r)" % self.base_url

    def _call(self, op: str, pod_id: str) -> Tuple[int, bytes]:
        method, path, payload = self.ops[op]
        key = self._environ.get(self._key_env, "")
        if not key:
            raise PodControlAuthError("no RunPod API key is configured (%s is empty)" % self._key_env)
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        body = None
        if method == "POST":
            headers["Content-Type"] = "application/json"; body = json.dumps(payload or {}).encode()
        status, raw = self._tx(method, self.base_url + path.format(id=pod_id), body, headers, self.timeout_s)
        text = raw.decode("utf-8", "replace").lower()
        if status in (401, 403):
            raise PodControlAuthError("RunPod refused the API key (HTTP %d); start/stop need the pods:write scope" % status)
        if status == 404:
            raise PodNotFoundError("the Pod was not found")
        if status == 409 and "concurrency" in text:
            raise PodCapacityError("RunPod's GPU concurrency limit blocks the start right now")
        if status == 429 or status >= 500:
            raise PodControlError("RunPod is busy or failing (HTTP %d)" % status)
        if status >= 400:
            if "gpu" in text and any(w in text for w in ("available", "unavailable", "capacity", "zero", "enough", "free")):
                raise PodCapacityError("the Pod's GPU is not available right now")
            raise PodControlError("RunPod rejected the request (HTTP %d)" % status)
        return status, raw

    def get(self, pod_id: str) -> PodInfo:
        _, raw = self._call("get", pod_id)
        try:
            d = json.loads(raw)
        except ValueError:
            raise PodControlError("RunPod sent an unreadable answer")
        if not isinstance(d, dict):
            raise PodControlError("RunPod sent an unreadable answer")
        return parse_pod(d, pod_id)

    def get_field_names(self, pod_id: str) -> List[str]:
        """READ-ONLY (one GET): the field names of the Pod record, no values. Lets the owner see which names RunPod really uses for datacenter, cloud and image."""
        _, raw = self._call("get", pod_id)
        try:
            d = json.loads(raw)
        except ValueError:
            raise PodControlError("RunPod sent an unreadable answer")
        if isinstance(d, dict) and "id" not in d and isinstance(d.get("pod"), dict):
            d = d["pod"]
        if not isinstance(d, dict):
            raise PodControlError("RunPod sent an unreadable answer")
        return field_names(d)

    def start(self, pod_id: str) -> None:
        self._call("start", pod_id)

    def stop(self, pod_id: str) -> None:
        self._call("stop", pod_id)


def selfcheck(control: PodControl, pod_id: str) -> Dict[str, object]:
    """READ-ONLY owner check of the key (GET one Pod only; never start or stop). Returns generic facts, never the key or a response body."""
    try:
        i = control.get(pod_id)
        return {"ok": True, "status": i.status, "gpu": i.gpu_name, "gpu_count": i.gpu_count, "cost_per_hr": i.cost_per_hr, "volume_gb": i.volume_gb, "volume_mount_path": i.volume_mount_path,
                "network_volume_attached": bool(i.network_mounts), "network_mount_path": i.network_mount_path, "network_volume_count": len(i.network_mounts),
                "gpu_id": i.gpu_id, "datacenter": i.datacenter, "cloud": i.cloud, "image_digest_readable": bool(i.image_digest),     # never the volume id or the digest itself
                "ssh_address_known": bool(i.host and i.ssh_port)}
    except PodControlError as e:
        return {"ok": False, "kind": e.kind, "reason": str(e)}


POD_ID_RE = re.compile(r"^[a-z0-9]{6,32}$")


def main(argv=None, control: Optional[PodControl] = None, environ=None, out=None) -> int:
    """Owner tool, ONE read-only GET with the key from RUNPOD_API_KEY (never run by an automatic test; tests inject a fake control):
         python -m worker.pod_control <pod id>             generic facts (status, GPU, price, datacenter, cloud, volume attached yes/no) as JSON
         python -m worker.pod_control --fields <pod id>    names-only listing of the Pod record (no policy file needed): safe field names, free-form maps and secret-looking names collapsed
    Neither prints the API key, a response value, a volume id, an image digest or an environment variable name, and neither can start, stop, create or terminate anything."""
    out = out or sys.stdout
    args = list(sys.argv[1:] if argv is None else argv)
    fields = args[:1] == ["--fields"]
    if fields:
        args = args[1:]
    if len(args) != 1 or not POD_ID_RE.fullmatch(args[0]):
        print("usage: python -m worker.pod_control [--fields] <pod id>   (read-only; needs RUNPOD_API_KEY in the environment; the id is lower-case letters and digits)", file=out)
        return 2
    ctl = control or RunPodRestControl(environ=environ)
    if fields:
        lister = getattr(ctl, "get_field_names", None)
        if lister is None:
            print("this control cannot list field names", file=out); return 2
        try:
            names = lister(args[0])
        except PodControlError as e:
            print("FAIL pod_read: %s (%s)" % (str(e)[:160], e.kind), file=out); return 1
        print("Pod record field names (no values; free-form maps and secret-looking names are shown as placeholders):\n  " + "\n  ".join(names), file=out)
        return 0
    res = selfcheck(ctl, args[0]); print(json.dumps(res), file=out)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
