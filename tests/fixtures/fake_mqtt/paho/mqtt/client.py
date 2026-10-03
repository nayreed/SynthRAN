"""In-process stand-in for the paho-mqtt 2.x client used by the staged runtime.

Published messages are appended to the JSON-lines file named by
``FAKE_MQTT_LOG``. ``loop_forever`` delivers the JSON-lines messages named by
``FAKE_MQTT_INBOX`` to a subscribed client and then disconnects.
"""

from __future__ import annotations

import json
import os

MQTTv311 = 4
MQTT_ERR_SUCCESS = 0
MQTT_ERR_NO_CONN = 4
MQTT_ERR_QUEUE_SIZE = 15


class CallbackAPIVersion:
    VERSION2 = 2


class ReasonCode:
    def __init__(self, value: int = 0) -> None:
        self.value = value

    @property
    def is_failure(self) -> bool:
        return self.value >= 0x80

    def __str__(self) -> str:
        return "Success" if not self.is_failure else "Failure"


class MQTTMessageInfo:
    def __init__(self, mid: int, rc: int) -> None:
        self.mid = mid
        self.rc = rc


class MQTTMessage:
    def __init__(self, topic: str, payload: bytes) -> None:
        self.topic = topic
        self.payload = payload
        self.retain = False
        self.dup = False


class _Socket:
    def __init__(self, source: str, peer: tuple[str, int]) -> None:
        self._source = source
        self._peer = peer

    def getsockname(self) -> tuple[str, int]:
        return (self._source or "127.0.0.1", 40000)

    def getpeername(self) -> tuple[str, int]:
        return self._peer


def _record(row: dict) -> None:
    with open(os.environ["FAKE_MQTT_LOG"], "a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True) + "\n")


class Client:
    def __init__(
        self, callback_api_version, client_id="", protocol=None, clean_session=True
    ) -> None:
        if callback_api_version != CallbackAPIVersion.VERSION2:
            raise ValueError("the staged runtime requires the VERSION2 callback API")
        self._mid = 0
        self._peer = ("", 0)
        self._source = ""
        self.on_connect = None
        self.on_publish = None
        self.on_subscribe = None
        self.on_disconnect = None
        self.on_message = None

    def username_pw_set(self, username, password=None) -> None:
        _record({"call": "username_pw_set", "username": username})

    def max_inflight_messages_set(self, value) -> None:
        pass

    def max_queued_messages_set(self, value) -> None:
        pass

    def connect(self, host, port=1883, keepalive=60, bind_address="") -> int:
        self._peer = (host, int(port))
        self._source = bind_address
        _record({"call": "connect", "host": host, "port": int(port)})
        return MQTT_ERR_SUCCESS

    def socket(self) -> _Socket:
        return _Socket(self._source, self._peer)

    def loop_start(self) -> None:
        self.on_connect(self, None, {}, ReasonCode(0), None)

    def loop_stop(self) -> None:
        pass

    def publish(self, topic, payload=None, qos=0, retain=False) -> MQTTMessageInfo:
        self._mid += 1
        _record({"call": "publish", "topic": topic, "payload": payload, "qos": qos})
        self.on_publish(self, None, self._mid, ReasonCode(0), None)
        return MQTTMessageInfo(self._mid, MQTT_ERR_SUCCESS)

    def subscribe(self, topic, qos=0) -> tuple[int, int]:
        self._mid += 1
        _record({"call": "subscribe", "topic": topic, "qos": qos})
        self.on_subscribe(self, None, self._mid, [ReasonCode(0)], None)
        return (MQTT_ERR_SUCCESS, self._mid)

    def loop_forever(self) -> None:
        self.on_connect(self, None, {}, ReasonCode(0), None)
        with open(os.environ["FAKE_MQTT_INBOX"], encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    message = json.loads(line)
                    self.on_message(
                        self,
                        None,
                        MQTTMessage(message["topic"], message["payload"].encode()),
                    )
        self.on_disconnect(self, None, {}, ReasonCode(0), None)

    def disconnect(self) -> int:
        _record({"call": "disconnect"})
        return MQTT_ERR_SUCCESS
