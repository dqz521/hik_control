# -*- coding: utf-8 -*-
"""海康 DS-K1T341M ISAPI 客户端。

该设备的 Digest 认证与 requests.HTTPDigestAuth 不兼容，统一使用 curl。
"""
import subprocess
import xml.etree.ElementTree as ET


class HikISAPIClient:
    DOOR_ENDPOINT = "/ISAPI/AccessControl/RemoteControl/door/1"
    VALID_DOOR_COMMANDS = {"open", "close", "alwaysOpen", "alwaysClose"}

    def __init__(self, config, runner=None):
        self._config = config
        self._base_url = f"http://{config['ip']}"
        self._timeout = config.get("timeout", 8)
        self._runner = runner or subprocess.run

    def _request(self, method, path, xml_body=None):
        timeout = float(self._timeout)
        status_marker = "\n__HIK_HTTP_STATUS__:"
        command = [
            "curl",
            "--silent",
            "--show-error",
            "--digest",
            "--user",
            f"{self._config['username']}:{self._config['password']}",
            "--connect-timeout",
            str(min(3.0, timeout)),
            "--max-time",
            str(timeout),
            "--request",
            method,
            "--write-out",
            status_marker + "%{http_code}",
        ]
        if xml_body is not None:
            command.extend([
                "--header",
                "Content-Type: application/xml; charset=UTF-8",
                "--data-binary",
                xml_body,
            ])
        command.append(self._base_url + path)

        try:
            result = self._runner(
                command,
                capture_output=True,
                text=True,
                timeout=timeout + 2,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, 0, "", f"ISAPI 请求超过 {timeout:g} 秒"

        output = result.stdout or ""
        body, separator, status_text = output.rpartition(status_marker)
        if not separator:
            body = output
            status_text = "0"
        try:
            status = int(status_text.strip())
        except ValueError:
            status = 0

        if result.returncode != 0:
            detail = (result.stderr or body or "未知 curl 错误").strip()
            return False, status, body, f"curl 错误 {result.returncode}: {detail[:200]}"
        if status != 200:
            return False, status, body, f"HTTP {status}: {body[:200]}"

        response_error = self._response_error(body)
        if response_error:
            return False, status, body, response_error
        return True, status, body, ""

    @staticmethod
    def _response_error(body):
        if "<ResponseStatus" not in body:
            return ""
        try:
            root = ET.fromstring(body)
            values = {
                element.tag.rsplit("}", 1)[-1]: (element.text or "").strip()
                for element in root.iter()
            }
            status_code = values.get("statusCode")
            if status_code and status_code != "1":
                status_string = values.get("statusString", "设备拒绝操作")
                sub_status = values.get("subStatusCode", "")
                return f"ISAPI {status_string} ({sub_status})".rstrip(" ()")
        except ET.ParseError:
            return "ISAPI 返回了无法解析的 XML"
        return ""

    def control_door(self, command):
        if command not in self.VALID_DOOR_COMMANDS:
            raise ValueError(f"不支持的门禁命令: {command}")
        xml_body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<RemoteControlDoor version="2.0" '
            'xmlns="http://www.isapi.org/ver20/XMLSchema">'
            f'<cmd>{command}</cmd>'
            '</RemoteControlDoor>'
        )
        success, _, _, error = self._request("PUT", self.DOOR_ENDPOINT, xml_body)
        if success:
            return True, f"{command} 命令已发送至 {self._config['model']}"
        return False, f"设备通信失败: {error}"

    def check_connection(self):
        success, _, _, error = self._request("GET", "/ISAPI/System/deviceInfo")
        return success, error
