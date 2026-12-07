"""Talking to ZKTeco machines over the ZK TCP/UDP protocol (pyzk).

Everything that touches sockets lives here, so the rest of the app deals in
punches and users rather than packets.
"""

from contextlib import contextmanager
from dataclasses import dataclass

DEFAULT_PORT = 4370
DEFAULT_TIMEOUT = 10
MAX_NAME_LENGTH = 24  # ZK firmware truncates user names


class DeviceUnreachable(Exception):
	def __init__(self, device_name, address, port, cause):
		self.device_name = device_name
		super().__init__(f"Could not reach {device_name} at {address}:{port} - {cause}")


@dataclass(frozen=True)
class RawPunch:
	user_id: str
	at: object  # naive datetime as the device recorded it
	state: int


def _zk_class():
	try:
		from zk import ZK
	except ImportError:
		raise DeviceUnreachable(
			"device", "-", "-", "the Python package 'pyzk' is not installed (bench pip install pyzk)"
		)
	return ZK


def communication_key(device) -> int:
	stored = device.get_password("device_password", raise_exception=False)
	try:
		return int(stored) if stored else 0
	except TypeError, ValueError:
		return 0


@contextmanager
def connected(device):
	"""Open a session to one machine and always release it.

	ommit_ping: pyzk otherwise shells out to `ping` first, which fails wherever
	ICMP is filtered even though the device port answers.
	"""
	ZK = _zk_class()
	port = int(device.port or DEFAULT_PORT)
	machine = ZK(
		device.ip_address,
		port=port,
		timeout=int(device.timeout or DEFAULT_TIMEOUT),
		password=communication_key(device),
		force_udp=bool(device.get("force_udp")),
		ommit_ping=True,
	)
	session = None
	try:
		try:
			session = machine.connect()
		except Exception as cause:
			raise DeviceUnreachable(device.name, device.ip_address, port, cause) from cause
		yield session
	finally:
		if session:
			for step in (session.enable_device, session.disconnect):
				try:
					step()
				except Exception:
					pass


def device_info(device) -> dict:
	with connected(device) as session:
		info = {}
		for key, getter in (
			("serial_number", "get_serialnumber"),
			("firmware", "get_firmware_version"),
			("platform", "get_platform"),
			("device_name", "get_device_name"),
		):
			try:
				info[key] = getattr(session, getter)()
			except Exception:
				pass
		try:
			session.read_sizes()
			info["users"] = session.users
			info["records"] = session.records
			info["fingers"] = session.fingers
		except Exception:
			pass
		try:
			info["device_time"] = str(session.get_time())
		except Exception:
			pass
		return info


def read_punches(device, since=None) -> list[RawPunch]:
	"""Every punch the device holds (after `since` when given), oldest first.

	The device is disabled during the read so nobody punches halfway through
	and leaves a torn log. Its memory is never cleared here.
	"""
	with connected(device) as session:
		try:
			session.disable_device()
		except Exception:
			pass
		records = session.get_attendance() or []

	punches = []
	for record in records:
		at = getattr(record, "timestamp", None)
		if at is None or (since and at < since):
			continue
		punches.append(
			RawPunch(
				user_id=str(getattr(record, "user_id", "")).strip(),
				at=at.replace(microsecond=0),
				state=getattr(record, "punch", 255),
			)
		)
	punches.sort(key=lambda p: p.at)
	return punches


def list_users(device) -> list[dict]:
	with connected(device) as session:
		return [
			{
				"uid": u.uid,
				"user_id": str(u.user_id),
				"name": u.name,
				"privilege": u.privilege,
				"card": u.card,
			}
			for u in session.get_users() or []
		]


def sync_users(device, upserts, removals) -> dict:
	"""Create/update and delete users in one session.

	upserts: [{"user_id": "1001", "name": "Asha K"}]; removals: ["1002", ...].
	Existing users keep their uid, privilege, password, group and card, so
	enrolled fingerprints stay attached to the same slot.
	"""
	result = {"created": 0, "updated": 0, "removed": 0, "failed": []}
	with connected(device) as session:
		try:
			session.disable_device()
		except Exception:
			pass
		users = {str(u.user_id): u for u in session.get_users() or []}
		next_uid = max([u.uid for u in users.values()] or [0]) + 1

		for row in upserts:
			user_id = str(row["user_id"]).strip()
			name = (row.get("name") or "")[:MAX_NAME_LENGTH]
			existing = users.get(user_id)
			try:
				if existing:
					if existing.name == name:
						continue
					session.set_user(
						uid=existing.uid,
						name=name,
						privilege=existing.privilege,
						password=existing.password,
						group_id=existing.group_id,
						user_id=user_id,
						card=existing.card,
					)
					result["updated"] += 1
				else:
					session.set_user(uid=next_uid, name=name, privilege=0, user_id=user_id)
					next_uid += 1
					result["created"] += 1
			except Exception as trouble:
				result["failed"].append(f"{user_id}: {trouble}")

		for user_id in removals:
			existing = users.get(str(user_id).strip())
			if not existing:
				continue
			try:
				session.delete_user(uid=existing.uid)
				result["removed"] += 1
			except Exception as trouble:
				result["failed"].append(f"remove {user_id}: {trouble}")
	return result


def erase_punches(device):
	"""Wipe the machine's attendance memory. Irreversible; never automatic."""
	with connected(device) as session:
		session.clear_attendance()
