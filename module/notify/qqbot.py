"""QQ official bot notification provider.

This module is intentionally lazy-imported by ``handle_notify`` so users who
do not configure QQ notifications do not need the optional websocket runtime.
"""

import asyncio
import argparse
import getpass
import json
import os
import sys
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import requests

from module.logger import logger


TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
GATEWAY_URL = "https://api.sgroup.qq.com/gateway/bot"
GROUP_MESSAGE_URL = "https://api.sgroup.qq.com/v2/groups/{group_openid}/messages"
PUBLIC_MESSAGES_INTENT = 1 << 25
DEFAULT_TIMEOUT = 20.0
MAX_MESSAGE_CHARS = 3800


class QQBotNotifyError(RuntimeError):
    """A sanitized error that is safe to write to the Alas log."""


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.seconds = max(float(seconds), 1.0)
        self.end = time.monotonic() + self.seconds

    def remaining(self) -> float:
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise QQBotNotifyError("QQBot request timed out")
        return remaining


def _safe_text(value: Any, limit: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    return text[:limit]


def _as_timeout(value: Any) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        raise QQBotNotifyError("QQBot timeout must be a number")
    if timeout <= 0:
        raise QQBotNotifyError("QQBot timeout must be greater than zero")
    return min(timeout, 120.0)


def _payload(config: Dict[str, Any]) -> Tuple[str, str, str, float]:
    appid = config.get("appid", config.get("app_id"))
    secret = config.get("secret", config.get("app_secret"))
    group_openid = config.get("group_openid")
    missing = []
    if not appid:
        missing.append("appid")
    if not secret:
        missing.append("secret")
    if not group_openid:
        missing.append("group_openid")
    if missing:
        raise QQBotNotifyError(
            "QQBot notifier missing config: {}".format(", ".join(missing))
        )
    return (
        str(appid),
        str(secret),
        str(group_openid),
        _as_timeout(config.get("timeout", DEFAULT_TIMEOUT)),
    )


def _format_message(title: Any, content: Any) -> str:
    title = _safe_text(title or "Alas notification", 300)
    content = "" if content is None else str(content)
    if content:
        text = "【{}】\n{}".format(title, content)
    else:
        text = "【{}】".format(title)
    return text[:MAX_MESSAGE_CHARS]


def _request_json(
    method: str,
    url: str,
    *,
    timeout: float,
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Any:
    try:
        response = requests.request(
            method,
            url,
            headers=headers,
            json=payload,
            timeout=(timeout, timeout),
        )
    except requests.RequestException as exc:
        raise QQBotNotifyError(
            "QQBot HTTP request failed: {}".format(exc.__class__.__name__)
        )

    try:
        data = response.json()
    except ValueError:
        data = None

    if not 200 <= response.status_code < 300:
        detail = ""
        if isinstance(data, dict):
            detail = data.get("message") or data.get("msg") or data.get("code") or ""
        if not detail:
            detail = response.reason or ""
        raise QQBotNotifyError(
            "QQBot HTTP {}: {}".format(response.status_code, _safe_text(detail))
        )
    return data


def _get_access_token(appid: str, secret: str, timeout: float) -> str:
    data = _request_json(
        "POST",
        TOKEN_URL,
        timeout=timeout,
        payload={"appId": appid, "clientSecret": secret},
    )
    if not isinstance(data, dict):
        raise QQBotNotifyError("QQBot access token response is not a JSON object")
    token = data.get("access_token")
    if not token:
        detail = data.get("message") or data.get("code") or "missing access_token"
        raise QQBotNotifyError("QQBot access token failed: {}".format(_safe_text(detail)))
    return str(token)


def _auth_headers(appid: str, access_token: str) -> Dict[str, str]:
    return {
        "Authorization": "QQBot {}".format(access_token),
        "X-Union-Appid": appid,
    }


def _get_gateway_url(appid: str, access_token: str, timeout: float) -> str:
    data = _request_json(
        "GET",
        GATEWAY_URL,
        timeout=timeout,
        headers=_auth_headers(appid, access_token),
    )
    if not isinstance(data, dict) or not data.get("url"):
        raise QQBotNotifyError("QQBot gateway URL was not returned")
    return str(data["url"])


def _post_group_message(
    appid: str,
    access_token: str,
    group_openid: str,
    content: str,
    timeout: float,
) -> Any:
    # Match the official botpy payload, including the optional keys set to
    # null, to stay compatible with the group message endpoint.
    payload = {
        "group_openid": group_openid,
        "msg_type": 0,
        "content": content,
        "embed": None,
        "ark": None,
        "message_reference": None,
        "media": None,
        "msg_id": None,
        "msg_seq": 1,
        "event_id": None,
        "markdown": None,
        "keyboard": None,
    }
    url = GROUP_MESSAGE_URL.format(group_openid=quote(group_openid, safe=""))
    return _request_json(
        "POST",
        url,
        timeout=timeout,
        headers=_auth_headers(appid, access_token),
        payload=payload,
    )


def _import_websockets():
    try:
        import websockets
    except ImportError:
        raise QQBotNotifyError(
            "QQBot notifier requires the 'websockets' Python package "
            "(it is included in Alas requirements.txt)"
        )
    return websockets


async def _recv_json(websocket: Any, deadline: _Deadline) -> Dict[str, Any]:
    try:
        raw = await asyncio.wait_for(websocket.recv(), timeout=deadline.remaining())
    except asyncio.TimeoutError:
        raise QQBotNotifyError("QQBot gateway timed out while waiting for READY")
    except Exception as exc:
        raise QQBotNotifyError(
            "QQBot gateway receive failed: {}".format(exc.__class__.__name__)
        )
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        message = json.loads(raw)
    except (TypeError, ValueError):
        raise QQBotNotifyError("QQBot gateway returned invalid JSON")
    if not isinstance(message, dict):
        raise QQBotNotifyError("QQBot gateway returned an unexpected event")
    return message


async def _heartbeat_loop(websocket: Any, interval: float, state: Dict[str, int]) -> None:
    while True:
        await asyncio.sleep(interval)
        await websocket.send(json.dumps({"op": 1, "d": state["seq"]}))


async def _identify_and_wait_ready(
    websocket: Any,
    access_token: str,
    deadline: _Deadline,
) -> Tuple[float, Dict[str, int]]:
    hello = await _recv_json(websocket, deadline)
    if hello.get("op") != 10:
        raise QQBotNotifyError("QQBot gateway did not send HELLO")
    hello_data = hello.get("d") or {}
    try:
        interval_ms = float(hello_data.get("heartbeat_interval", 30000))
    except (TypeError, ValueError):
        interval_ms = 30000.0
    heartbeat_interval = max(interval_ms / 1000.0, 1.0)

    await websocket.send(
        json.dumps(
            {
                "op": 2,
                "d": {
                    "token": "QQBot {}".format(access_token),
                    "intents": PUBLIC_MESSAGES_INTENT,
                    "shard": [0, 1],
                },
            }
        )
    )

    state = {"seq": 0}
    while True:
        event = await _recv_json(websocket, deadline)
        op = event.get("op")
        seq = event.get("s")
        if isinstance(seq, int) and seq > state["seq"]:
            state["seq"] = seq
        if op == 1:
            await websocket.send(json.dumps({"op": 1, "d": state["seq"]}))
        elif op == 9:
            raise QQBotNotifyError("QQBot gateway rejected the session")
        elif op == 7:
            raise QQBotNotifyError("QQBot gateway requested a reconnect")
        elif op == 0 and event.get("t") == "READY":
            return heartbeat_interval, state


async def _send_via_gateway(
    appid: str,
    secret: str,
    group_openid: str,
    content: str,
    timeout: float,
) -> Any:
    websockets = _import_websockets()
    deadline = _Deadline(timeout)

    access_token = _get_access_token(appid, secret, deadline.remaining())
    gateway_url = _get_gateway_url(appid, access_token, deadline.remaining())
    loop = asyncio.get_running_loop()

    try:
        async with websockets.connect(
            gateway_url,
            open_timeout=deadline.remaining(),
            close_timeout=2,
            ping_interval=None,
            max_size=2 ** 20,
        ) as websocket:
            heartbeat_interval, state = await _identify_and_wait_ready(
                websocket, access_token, deadline
            )
            heartbeat_task = asyncio.create_task(
                _heartbeat_loop(websocket, heartbeat_interval, state)
            )
            try:
                remaining = deadline.remaining()
                return await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        _post_group_message,
                        appid,
                        access_token,
                        group_openid,
                        content,
                        remaining,
                    ),
                    timeout=remaining,
                )
            finally:
                heartbeat_task.cancel()
                await asyncio.gather(heartbeat_task, return_exceptions=True)
    except QQBotNotifyError:
        raise
    except Exception as exc:
        raise QQBotNotifyError(
            "QQBot gateway connection failed: {}".format(exc.__class__.__name__)
        )


async def _listen_for_group_openid(
    appid: str,
    secret: str,
    timeout: float,
) -> str:
    websockets = _import_websockets()
    deadline = _Deadline(timeout)
    access_token = _get_access_token(appid, secret, deadline.remaining())
    gateway_url = _get_gateway_url(appid, access_token, deadline.remaining())

    try:
        async with websockets.connect(
            gateway_url,
            open_timeout=deadline.remaining(),
            close_timeout=2,
            ping_interval=None,
            max_size=2 ** 20,
        ) as websocket:
            heartbeat_interval, state = await _identify_and_wait_ready(
                websocket, access_token, deadline
            )
            heartbeat_task = asyncio.create_task(
                _heartbeat_loop(websocket, heartbeat_interval, state)
            )
            try:
                while True:
                    event = await _recv_json(websocket, deadline)
                    op = event.get("op")
                    seq = event.get("s")
                    if isinstance(seq, int) and seq > state["seq"]:
                        state["seq"] = seq
                    if op == 1:
                        await websocket.send(json.dumps({"op": 1, "d": state["seq"]}))
                    elif op == 9:
                        raise QQBotNotifyError("QQBot gateway rejected the session")
                    elif op == 7:
                        raise QQBotNotifyError("QQBot gateway requested a reconnect")
                    elif op == 0 and event.get("t") == "GROUP_AT_MESSAGE_CREATE":
                        data = event.get("d") or {}
                        group_openid = data.get("group_openid")
                        if group_openid:
                            return str(group_openid)
            finally:
                heartbeat_task.cancel()
                await asyncio.gather(heartbeat_task, return_exceptions=True)
    except QQBotNotifyError:
        raise
    except Exception as exc:
        raise QQBotNotifyError(
            "QQBot gateway listen failed: {}".format(exc.__class__.__name__)
        )


def _run_coroutine(factory):
    """Run a coroutine in this thread, or a helper thread if a loop exists."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result = {}

    def runner():
        try:
            result["value"] = asyncio.run(factory())
        except BaseException as exc:
            result["error"] = exc

    thread = threading.Thread(target=runner, name="alas-qqbot-notify", daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result.get("value")


def send_qqbot_notify(config: Dict[str, Any], **kwargs: Any) -> bool:
    """Send one notification through the QQ official group message API."""
    try:
        appid, secret, group_openid, timeout = _payload(config)
        content = _format_message(kwargs.get("title"), kwargs.get("content"))
        _run_coroutine(
            lambda: asyncio.wait_for(
                _send_via_gateway(appid, secret, group_openid, content, timeout),
                timeout=timeout + 2,
            )
        )
    except QQBotNotifyError as exc:
        logger.error(str(exc))
        return False
    except asyncio.TimeoutError:
        logger.error("QQBot notification timed out")
        return False
    except Exception as exc:
        # Never dump the config: it contains AppSecret.
        logger.error("QQBot notification failed: {}".format(exc.__class__.__name__))
        return False
    logger.info("QQBot notification sent")
    return True


def learn_group_openid(appid: str, secret: str, timeout: float = 120.0) -> str:
    """Listen for one group @ event and return its group_openid."""
    return _run_coroutine(
        lambda: asyncio.wait_for(
            _listen_for_group_openid(appid, secret, timeout),
            timeout=timeout + 2,
        )
    )


def _cli(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Get a QQ group_openid or test the built-in QQBot notifier."
    )
    parser.add_argument("--appid", default=os.getenv("QQ_APPID"))
    parser.add_argument("--group-openid", default=os.getenv("QQ_GROUP_OPENID"))
    parser.add_argument("--timeout", type=float, default=120.0)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--listen",
        action="store_true",
        help="Listen for a group @ message and print its group_openid.",
    )
    mode.add_argument(
        "--test",
        action="store_true",
        help="Send a test notification to --group-openid.",
    )
    parser.add_argument("--title", default="Alas QQBot test")
    parser.add_argument("--content", default="If you receive this, QQBot notification works.")
    args = parser.parse_args(argv)

    appid = args.appid
    if not appid:
        parser.error("--appid or QQ_APPID is required")
    secret = os.getenv("QQ_APPSECRET")
    if not secret:
        secret = getpass.getpass("QQ AppSecret: ")
    if not secret:
        parser.error("QQ_APPSECRET is required")

    try:
        if args.listen:
            print("Waiting for a group @ message (timeout: {}s)...".format(args.timeout))
            group_openid = learn_group_openid(str(appid), str(secret), args.timeout)
            print("group_openid={}".format(group_openid))
            return 0

        if not args.group_openid:
            parser.error("--group-openid or QQ_GROUP_OPENID is required with --test")
        ok = send_qqbot_notify(
            {
                "appid": str(appid),
                "secret": str(secret),
                "group_openid": str(args.group_openid),
                "timeout": args.timeout,
            },
            title=args.title,
            content=args.content,
        )
        return 0 if ok else 1
    except QQBotNotifyError as exc:
        print("QQBot error: {}".format(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_cli())
