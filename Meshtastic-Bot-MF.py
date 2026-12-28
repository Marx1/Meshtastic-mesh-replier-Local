#!/usr/bin/python3

#Hevily modified version https://github.com/OH1KK/Meshtastic-mesh-replier/
#Modified by KG6MDW https://github.com/Marx1/Meshtastic-mesh-replier-Local/

import time
import meshtastic
import meshtastic.serial_interface
from meshtastic.protobuf import portnums_pb2
from pubsub import pub
import datetime
import binascii
import logging
import sys
from logging.handlers import RotatingFileHandler
#from http.server import BaseHTTPRequestHandler, HTTPServer
#from socketserver import ThreadingTCPServer
import threading
import urllib.parse
#import socket
#import os
#import errno


#Database (simple text file) of nodes we've messaged.
nodelist = []
open("messagednodes-mf.txt", "a").close()
with open("messagednodes-mf.txt", "r") as f:
    for line in f:
        line = line.strip()
        if line:
            try:
                nodelist.append(int(line))
            except ValueError:
                pass  # skip lines that aren't valid integers

# Configure logging
logger = logging.getLogger('MeshReplier')
logger.setLevel(logging.INFO)

# Remove existing handlers to prevent duplication
logger.handlers = []

# Console handler
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(console_handler)

# File handler for /tmp/mesh-replier.log
file_handler = RotatingFileHandler('/tmp/mesh-replier-mf.log', maxBytes=10*1024*1024, backupCount=5)
file_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(file_handler)

# Disable propagation to prevent Meshtastic's logger from duplicating output
logger.propagate = False

# Configure Meshtastic's logger to avoid console output
meshtastic_logger = logging.getLogger('meshtastic')
meshtastic_logger.handlers = []  # Remove any existing handlers
meshtastic_logger.propagate = False  # Prevent propagation to root logger
meshtastic_logger.addHandler(logging.NullHandler())  # Suppress output

# Global Meshtastic interface (to be initialized later)
interface = None

# Track active remote-node queries so the same node is not queried repeatedly
# while we are waiting for its response over RF.
pending_node_queries = set()
pending_node_queries_lock = threading.Lock()


def get_node_record(interface, node_id):
    """Return the current cached NodeDB record for node_id, if available."""
    try:
        if hasattr(interface, 'nodesByNum'):
            node = interface.nodesByNum.get(node_id)
            if node:
                return node
    except Exception:
        pass

    try:
        lookup_key = f"!{node_id:08x}"
        return interface.nodes.get(lookup_key)
    except Exception:
        return None


def get_node_names(interface, node_id):
    """Return cached long/short names without generating RF traffic."""
    node = get_node_record(interface, node_id)
    if node and 'user' in node:
        long_name = node['user'].get('longName', 'Unknown')
        short_name = node['user'].get('shortName', 'UNK')
        return long_name, short_name

    hex_id = f"{node_id:08x}"[-4:]
    return f"Meshtastic {hex_id}", hex_id


def log_remote_node_record(node_id, node):
    """Log the useful identity and device information currently known for a node."""
    if not node:
        logger.info(f"No cached NodeDB information available for 0x{node_id:x}")
        return

    user = node.get('user', {})
    long_name = user.get('longName', 'Unknown')
    short_name = user.get('shortName', 'UNK')
    hw_model = user.get('hwModel', 'Unknown')
    role = user.get('role', 'Unknown')

    fields = [
        f"node=0x{node_id:x}",
        f"longName='{long_name}'",
        f"shortName='{short_name}'",
        f"hwModel='{hw_model}'",
        f"role='{role}'",
    ]

    if 'lastHeard' in node:
        fields.append(f"lastHeard={node['lastHeard']}")
    if 'snr' in node:
        fields.append(f"snr={node['snr']} dB")
    if 'hopsAway' in node:
        fields.append(f"hopsAway={node['hopsAway']}")

    device_metrics = node.get('deviceMetrics', {})
    if device_metrics:
        if 'batteryLevel' in device_metrics:
            fields.append(f"battery={device_metrics['batteryLevel']}%")
        if 'voltage' in device_metrics:
            fields.append(f"voltage={device_metrics['voltage']} V")
        if 'channelUtilization' in device_metrics:
            fields.append(f"channelUtilization={device_metrics['channelUtilization']}%")
        if 'airUtilTx' in device_metrics:
            fields.append(f"airUtilTx={device_metrics['airUtilTx']}%")
        if 'uptimeSeconds' in device_metrics:
            fields.append(f"uptime={device_metrics['uptimeSeconds']} s")

    logger.info("Remote node info: " + ", ".join(fields))


def query_remote_node(interface, node_id):
    """Request fresh NodeInfo and device telemetry from a remote node."""
    try:
        logger.info(f"Requesting fresh NodeInfo from remote node 0x{node_id:x}")
        # Meshtastic Python does not expose SerialInterface.requestNodeInfo().
        # A NodeInfo request is an empty NODEINFO_APP packet with
        # wantResponse=True. The remote node's reply is processed by the
        # library and updates the local NodeDB asynchronously.
        interface.sendData(
            b"",
            destinationId=node_id,
            portNum=portnums_pb2.PortNum.NODEINFO_APP,
            wantAck=True,
            wantResponse=True,
            channelIndex=0
        )
    except Exception as e:
        logger.warning(f"Failed to request NodeInfo from 0x{node_id:x}: {e}")

    try:
        logger.info(f"Requesting device telemetry from remote node 0x{node_id:x}")
        interface.sendTelemetry(
            destinationId=node_id,
            wantResponse=True,
            channelIndex=0,
            telemetryType="device_metrics"
        )
    except Exception as e:
        logger.warning(f"Failed to request telemetry from 0x{node_id:x}: {e}")


def handle_new_direct_node(interface, node_id):
    """Query a newly heard direct node, wait briefly for NodeDB updates, then greet it."""
    with pending_node_queries_lock:
        if node_id in pending_node_queries:
            return
        pending_node_queries.add(node_id)

    try:
        query_remote_node(interface, node_id)

        # NodeInfo and telemetry responses are processed asynchronously by the
        # Meshtastic library and written into the NodeDB. Give them a few
        # seconds to arrive without blocking the receive callback.
        deadline = time.monotonic() + 5.0
        last_snapshot = None
        while time.monotonic() < deadline:
            node = get_node_record(interface, node_id)
            if node:
                last_snapshot = node
                user = node.get('user', {})
                metrics = node.get('deviceMetrics', {})
                if user and metrics:
                    break
            time.sleep(0.2)

        node = get_node_record(interface, node_id) or last_snapshot
        log_remote_node_record(node_id, node)
        sender_long_name, sender_short_name = get_node_names(interface, node_id)

        logger.info(
            f"Direct packet from {node_id:x} ({sender_long_name}/{sender_short_name}) "
            "not in local DB; sending automated welcome"
        )

        greeting_name = sender_long_name if sender_long_name and not sender_long_name.startswith("Meshtastic ") else "friend"
        msg = (
            f"Hello {greeting_name}, it looks like you're at Pacificon. "
            "I saw a packet from you directly. We are using a special event settings at Pacificon; "
            "you can get them here: https://www.pacificon.org/events/meshtastic"
        )
        try:
            sent = interface.sendText(
                msg,
                destinationId=node_id,
                wantAck=True,
                wantResponse=False,
                channelIndex=0,
            )
            packet_id = getattr(sent, "id", None)
            logger.info(
                f"Queued first welcome message to 0x{node_id:x}"
                + (f" (packet ID {packet_id})" if packet_id is not None else "")
            )
        except Exception as e:
            logger.error(f"Failed to send first welcome message to 0x{node_id:x}: {e}")

        # Do not queue both text packets back-to-back. The radio may still be
        # handling the NodeInfo/telemetry exchange and reliable delivery of
        # the first welcome packet. Give it a separate transmit opportunity.
        time.sleep(3.0)

        msg = (
            "The rest of the SF Bay area uses Medium Fast. If you would like to join our mesh "
            "after Pacificon, check us out at https://bayme.sh"
        )
        try:
            sent = interface.sendText(
                msg,
                destinationId=node_id,
                wantAck=True,
                wantResponse=False,
                channelIndex=0,
            )
            packet_id = getattr(sent, "id", None)
            logger.info(
                f"Queued second welcome message to 0x{node_id:x}"
                + (f" (packet ID {packet_id})" if packet_id is not None else "")
            )
        except Exception as e:
            logger.error(f"Failed to send second welcome message to 0x{node_id:x}: {e}")

    finally:
        with pending_node_queries_lock:
            pending_node_queries.discard(node_id)


def onNodeUpdated(node):
    """Log NodeDB changes, including replies to NodeInfo/telemetry requests."""
    if not isinstance(node, dict):
        logger.info(f"NodeDB update received: {node}")
        return

    node_id = node.get('num')
    if node_id is None:
        user = node.get('user', {})
        node_id_string = user.get('id', '')
        if isinstance(node_id_string, str) and node_id_string.startswith('!'):
            try:
                node_id = int(node_id_string[1:], 16)
            except ValueError:
                node_id = None

    if node_id is not None:
        log_remote_node_record(node_id, node)


def onReceive(packet, interface):  # called when a packet arrives
    global nodelist
    now = datetime.datetime.now()
    timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
    #logger.info(f"{timestamp} received: {packet}")

    pFrom = packet.get('from', 0)
    pTo = packet.get('to', 0)

    # Get cached node names. Active querying is only done for a newly heard
    # direct node, below, so every packet does not generate extra mesh traffic.
    try:
        from_long_name, from_short_name = get_node_names(interface, pFrom)
    except Exception as e:
        logger.error(f"Error getting node names for {pFrom:x}: {e}")
        from_long_name, from_short_name = f"Unknown_{pFrom:x}", f"UNK_{pFrom:x}"

    # Check if packet was received directly or relayed
    hop_start = packet.get('hopStart', 0)
    hop_limit = packet.get('hopLimit', 0)
    relay_node = packet.get('relayNode', 0)

    # Prepare SNR and RSSI if both exist
    signal_info = ""
    if 'rxSnr' in packet and 'rxRssi' in packet:
        signal_info = f", SNR: {packet['rxSnr']} dB, RSSI: {packet['rxRssi']} dBm"

    if hop_start == hop_limit and pFrom != interface.myInfo.my_node_num:
        logger.info(f"{timestamp} Direct packet received. From {pFrom:x} ({from_long_name}/{from_short_name}) to {pTo:x}, relayNode: {relay_node} (0x{relay_node:x}){signal_info}")
        relay_info = "direct"
    else:
        #logger.info(f"{timestamp} Relayed packet received. From {pFrom:x} ({from_long_name}/{from_short_name}) to {pTo:x}, relayNode: {relay_node} (0x{relay_node:x}){signal_info}")
        relay_info = f"relayed via {relay_node:x}"

    if 'decoded' in packet:
        portnum = packet['decoded'].get('portnum', 'UNKNOWN')
        logger.info(f"Got a decoded packet ({portnum})")

        # Explicitly log NodeInfo responses. The library also updates NodeDB
        # and publishes meshtastic.node.updated for these packets.
        if portnum == 'NODEINFO_APP':
            user = packet['decoded'].get('user', {})
            if user:
                logger.info(
                    f"NodeInfo response from {pFrom:x}: "
                    f"longName='{user.get('longName', 'Unknown')}', "
                    f"shortName='{user.get('shortName', 'UNK')}', "
                    f"hwModel='{user.get('hwModel', 'Unknown')}', "
                    f"role='{user.get('role', 'Unknown')}'"
                )
            else:
                logger.info(f"NodeInfo packet received from {pFrom:x}")

        # Explicitly log device telemetry responses.
        elif portnum == 'TELEMETRY_APP':
            telemetry = packet['decoded'].get('telemetry', {})
            device_metrics = telemetry.get('deviceMetrics', {}) if telemetry else {}
            if device_metrics:
                logger.info(f"Device telemetry response from {pFrom:x}: {device_metrics}")
            else:
                logger.info(f"Telemetry packet received from {pFrom:x}: {telemetry}")

        # Handle all text message packets
        elif portnum == 'TEXT_MESSAGE_APP':
            text = packet['decoded'].get('text', '')
            channel = packet.get('channel', 'N/A')

            logger.info(f"Text message from {pFrom:x} ({from_long_name}/{from_short_name}) to {pTo:x} on channel {channel}: {text}")
            print(f"Relayinfo: {relay_info}")

            if pTo == interface.myInfo.my_node_num:
                print(text.strip().lower())
                if text.strip().lower() == "ping":
                    msg = f"pong {timestamp}."
                    if 'rxSnr' in packet:
                        msg += f" rxSNR {packet['rxSnr']} dB"
                    if 'rxRssi' in packet:
                        msg += f" RSSI {packet['rxRssi']} dBm"
                    msg += f" ({relay_info})"
                    logger.info(f"It's a ping packet. Replying with {msg}")
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)
                    except Exception as e:
                        logger.error(f"Failed to send pong: {e}")
                else:
                    msg = "I'm just a bot. If you need assistance contact Trevor KG6MDW on the BAYME.sh discord."
                    logger.info("It's some other message. Replying with canned response")
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)
                    except Exception as e:
                        logger.error(f"Failed to send automessage: {e}")

            else:
                # Respond only once to a newly heard direct node.
                if pFrom not in nodelist and relay_info == "direct":
                    nodelist.append(pFrom)
                    with open("messagednodes-mf.txt", "w") as f:
                        for node_id in nodelist:
                            f.write(f"{node_id}\n")

                    logger.info(
                        f"New direct node 0x{pFrom:x}; starting NodeInfo/telemetry exchange "
                        "before automated welcome"
                    )
                    threading.Thread(
                        target=handle_new_direct_node,
                        args=(interface, pFrom),
                        daemon=True,
                        name=f"node-query-{pFrom:x}"
                    ).start()
                else:
                    logger.info("Not a 0-hop message or node already in database. Ignoring")
    else:
        logger.info("Received a packet, but we couldn't decode it")

def onConnection(interface, topic=pub.AUTO_TOPIC):  # called when connection is established
    logger.info(f"Connected to radio. My node ID: {interface.myInfo.my_node_num} (0x{interface.myInfo.my_node_num:x})")
    logger.info("Waiting for messages")

# Subscribe to connection and receive events
pub.subscribe(onReceive, "meshtastic.receive")
pub.subscribe(onConnection, "meshtastic.connection.established")
pub.subscribe(onNodeUpdated, "meshtastic.node.updated")

# Initialize serial interface
try:
    interface = meshtastic.serial_interface.SerialInterface(devPath='/dev/meshtastic-mf')
except Exception as e:
    logger.error(f"Failed to connect to radio: {e}")
    sys.exit(1)

# Start HTTP server in a separate thread
#http_thread = threading.Thread(target=run_http_server, daemon=True)
#http_thread.start()

try:
    while True:
        time.sleep(1)  # Keep the main thread running for Meshtastic events
except KeyboardInterrupt:
    logger.info("Shutting down...")
    interface.close()  # Close the Meshtastic interface
    sys.exit(0)
