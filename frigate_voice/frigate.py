# FILE: frigate.py - the connection to Frigate NVR.
# FrigateMQTT receives live detections; FrigateHTTP asks Frigate questions and fetches pictures.
"""Talking to Frigate: MQTT for live events, HTTP for faces and camera frames."""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# For writing log messages.
import logging
# Type hint for "a function".
from typing import Callable

# Library for making web (HTTP) requests.
import requests

# The Frigate connection settings.
from .config import FrigateCfg

# This file's logger.
log = logging.getLogger(__name__)


# Receives Frigate's live messages.
class FrigateMQTT:
    """Subscribes to Frigate's topics and passes each message to on_message(topic, payload)."""

    # Set up, but don't connect yet. The two functions passed in are called for messages and connection
    # changes.
    def __init__(self, cfg: FrigateCfg, on_message: Callable[[str, bytes], None],
                 on_connection: Callable[[bool], None]):
        # Keep the settings.
        self.cfg = cfg
        # Function to call for each message (App.on_mqtt).
        self.on_message = on_message
        # Function to call when connected or disconnected (App.on_mqtt_connection).
        self.on_connection = on_connection
        # Topic prefix, normally "frigate".
        p = cfg.topic_prefix
        # The message topics to subscribe to.
        self.topics = [
            # Objects appearing, moving and leaving.
            f"{p}/events",
            # Face recognition results.
            f"{p}/tracked_object_update",
            # Whether Frigate itself is online or offline.
            f"{p}/available",
            f"{p}/+/status/detect",   # camera stream health (online/offline)
            f"{p}/+/detect/state",    # retained ON/OFF per camera: tells us the camera names on connect
        ]
        # The MQTT client; created in start().
        self._client = None
        # Becomes True when we disconnect on purpose.
        self._stopping = False

    # Connect to the broker and begin receiving.
    def start(self) -> None:
        # Load the MQTT library only when it's needed.
        import paho.mqtt.client as mqtt

        # Try the newer library's way of creating a client.
        try:  # paho-mqtt 2.x
            # Create the client using the version 2 interface.
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="frigate-voice")
        except AttributeError:  # paho-mqtt 1.x
            # Older library: create the client the original way.
            client = mqtt.Client(client_id="frigate-voice")
        # If a username is configured...
        if self.cfg.mqtt_user:
            # ...log in with it.
            client.username_pw_set(self.cfg.mqtt_user, self.cfg.mqtt_password)

        # Runs automatically when the broker answers our connection request.
        def on_connect(c, userdata, flags, rc, *args):
            # Did it succeed? Older libraries give a number (0 = success), newer ones an object.
            ok = (rc == 0) if isinstance(rc, int) else not getattr(rc, "is_failure", False)
            # If connected...
            if ok:
                # ...go through each topic...
                for t in self.topics:
                    # ...and subscribe to it.
                    c.subscribe(t)
                # Record the success in the log.
                log.info("MQTT connected; subscribed to %s", ", ".join(self.topics))
            # Tell the app whether it worked.
            self.on_connection(ok)

        # Runs automatically when the connection is lost.
        def on_disconnect(c, userdata, *args):
            # If we disconnected on purpose...
            if self._stopping:
                # ...there's nothing to report.
                return
            # Otherwise log the problem...
            log.warning("MQTT disconnected")
            # ...and tell the app, so the user hears about it.
            self.on_connection(False)

        # Runs automatically for every message received.
        def on_message(c, userdata, msg):
            # Guard against a bad message.
            try:
                # Pass the message on to the app.
                self.on_message(msg.topic, msg.payload)
            # If handling it fails...
            except Exception:  # noqa: BLE001
                # ...log the error and keep running.
                log.exception("Error handling %s", msg.topic)

        # Register the connect function above.
        client.on_connect = on_connect
        # Register the disconnect function.
        client.on_disconnect = on_disconnect
        # Register the message function.
        client.on_message = on_message
        # If the link drops, retry after 1 second, rising to at most 10.
        client.reconnect_delay_set(min_delay=1, max_delay=10)
        # Begin connecting without making the app wait; check the link every 30 s.
        client.connect_async(self.cfg.mqtt_host, self.cfg.mqtt_port, keepalive=30)
        # Run the MQTT client on its own background thread.
        client.loop_start()
        # Keep the client so stop() can use it.
        self._client = client

    # Disconnect when the app closes.
    def stop(self) -> None:
        # Mark this as deliberate.
        self._stopping = True
        # If a connection was ever started...
        if self._client is not None:
            # ...stop the background thread...
            self._client.loop_stop()
            # ...and disconnect.
            self._client.disconnect()


# Asks Frigate for information over HTTP.
class FrigateHTTP:
    # timeout: seconds to wait for a reply before giving up.
    def __init__(self, cfg: FrigateCfg, timeout: float = 2.0):
        # Keep the settings.
        self.cfg = cfg
        # Keep the time limit.
        self.timeout = timeout

    # Get the names of people Frigate can recognize.
    def face_names(self) -> list[str] | None:
        """Names in Frigate's Face Library (GET /api/faces). None if unavailable."""
        # Frigate may not be reachable.
        try:
            # Ask Frigate for its face list.
            r = requests.get(f"{self.cfg.api_url}/api/faces", timeout=self.timeout)
            # Raise an error if Frigate answered with one.
            r.raise_for_status()
            # Decode the JSON reply.
            data = r.json()
        # If anything went wrong...
        except Exception as e:  # noqa: BLE001
            # ...note it in the log...
            log.info("Couldn't read Frigate's face library: %s", e)
            # ...and report "unavailable".
            return None
        # The names are a dictionary's keys, or the list itself.
        names = data.keys() if isinstance(data, dict) else data
        # Return them sorted, leaving out Frigate's special "train" and "unknown" entries.
        return sorted(n for n in names if isinstance(n, str) and n.lower() not in ("train", "unknown"))

    # Find out whether video is arriving from the camera.
    def camera_fps(self) -> float | None:
        """Frames per second Frigate is receiving from our camera (GET /api/stats). None if unknown."""
        # Frigate may not be reachable.
        try:
            # Ask for Frigate's statistics.
            r = requests.get(f"{self.cfg.api_url}/api/stats", timeout=self.timeout)
            # Raise an error if Frigate answered with one.
            r.raise_for_status()
            # Pick out our camera's statistics.
            cam = r.json().get("cameras", {}).get(self.cfg.camera)
            # Return its frame rate, or None if the camera isn't listed.
            return float(cam.get("camera_fps", 0)) if cam else None
        # If anything went wrong...
        except Exception as e:  # noqa: BLE001
            # ...note it (only visible with -v)...
            log.debug("Couldn't read Frigate stats: %s", e)
            # ...and report "unknown".
            return None

    # Get the objects Frigate is tracking at this moment.
    def in_progress_events(self) -> list[dict] | None:
        """Objects Frigate is tracking right now (GET /api/events?in_progress=1). None if unavailable.

        Used to fill in stationary objects, which send no MQTT messages while they stay put.
        """
        # The search options: unfinished events, our camera only, at most 100, no pictures.
        params = {"in_progress": 1, "cameras": self.cfg.camera, "camera": self.cfg.camera,
                  "limit": 100, "include_thumbnails": 0}
        # Frigate may not be reachable.
        try:
            # Send the request.
            r = requests.get(f"{self.cfg.api_url}/api/events", params=params, timeout=self.timeout)
            # Raise an error if Frigate answered with one.
            r.raise_for_status()
            # Decode the JSON reply.
            data = r.json()
        # If anything went wrong...
        except Exception as e:  # noqa: BLE001
            # ...note it in the log...
            log.info("Couldn't read Frigate's in-progress events: %s", e)
            # ...and report "unavailable".
            return None
        # Return the valid entries, or None if the reply wasn't a list.
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else None

    # Get a still picture from the camera, for sign reading.
    def frame_jpeg(self) -> bytes | None:
        """Newest camera frame: full resolution from go2rtc, else Frigate's latest.jpg."""
        # The places to get a picture, best first.
        urls = [
            # Full-resolution picture from go2rtc.
            f"{self.cfg.go2rtc_url}/api/frame.jpeg?src={self.cfg.camera}",
            # Smaller picture from Frigate itself.
            f"{self.cfg.api_url}/api/{self.cfg.camera}/latest.jpg",
        ]
        # Try each place in turn.
        for url in urls:
            # It may fail.
            try:
                # Request the picture.
                r = requests.get(url, timeout=self.timeout)
                # Check that it really is a JPEG (they all start with bytes FF D8).
                if r.ok and r.content[:2] == b"\xff\xd8":
                    # Return the picture.
                    return r.content
            # If the request failed...
            except Exception as e:  # noqa: BLE001
                # ...log it and try the next place.
                log.info("Frame from %s failed: %s", url, e)
        # No picture available.
        return None
