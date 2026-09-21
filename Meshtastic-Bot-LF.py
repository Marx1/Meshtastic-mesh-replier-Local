#!/usr/bin/python3

#Hevily modified version https://github.com/OH1KK/Meshtastic-mesh-replier/
#Modified by KG6MDW https://github.com/Marx1/Meshtastic-mesh-replier-Local/

import time
import meshtastic
import meshtastic.serial_interface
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
open("messagednodes-lf.txt", "a").close()
with open("messagednodes-lf.txt", "r") as f:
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
file_handler = RotatingFileHandler('/tmp/mesh-replier-lf.log', maxBytes=10*1024*1024, backupCount=5)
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

def get_node_names(interface, node_id):
    """Retrieve longName and shortName from NodeDB for a given node ID (integer)."""
    node = interface.nodes.get(f"!{node_id:08x}", None)
    if node and 'user' in node:
        long_name = node['user'].get('longName', 'Unknown')
        short_name = node['user'].get('shortName', 'UNK')
        return long_name, short_name
    hex_id = f"{node_id:08x}"[-4:]
    return f"Meshtastic {hex_id}", hex_id

def onReceive(packet, interface):  # called when a packet arrives
    global nodelist
    now = datetime.datetime.now()
    timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
    #logger.info(f"{timestamp} received: {packet}")
   
    pFrom = packet['from']
    pTo = packet['to']
    
    # Get node names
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
        logger.info("Got a decoded packet")
        portnum = packet['decoded'].get('portnum', 'UNKNOWN')
        # Handle all text message packets
        if portnum == 'TEXT_MESSAGE_APP':
            text = packet['decoded'].get('text', '')
            channel = packet.get('channel', 'N/A')

            logger.info(f"Text message from {pFrom:x} ({from_long_name}/{from_short_name}) to {pTo:x} on channel {channel}: {text}")
            print(f"Relayinfo: {relay_info}")

            if pTo == interface.myInfo.my_node_num:
                print(text.strip().lower())
                if text.strip().lower() == "ping":  # Use b'ping' for byte string comparison
                    # Format timestamp to show only seconds
                    timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
                    msg = f"pong {timestamp}. rxSNR {packet['rxSnr']} dB RSSI {packet['rxRssi']} dBm ({relay_info})"
                    logger.info(f"It's a ping packet. Replying with {msg}")
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)
                    except Exception as e:
                        logger.error(f"Failed to send pong: {e}")
                    
                else:
                    # Format timestamp to show only seconds
                    timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
                    msg = "I'm just a bot. If you need assistance contact Trevor KG6MDW on the BAYME.sh discord."
                    logger.info(f"It's a some other message. Replying with canned response")
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)

                    except Exception as e:
                        logger.error(f"Failed to send automessage: {e}")

            else:    
            # Do a responce if the node is not in the local DB.
                if pFrom not in nodelist and relay_info == "direct" : 
                    #add it to the list
                    nodelist.append(pFrom)
                    with open("messagednodes-lf.txt", "w") as f:
                        for node_id in nodelist:
                            f.write(f"{node_id}\n")

                    logger.info(f"We heard a packet from a node not in our database. Replying with with automated message")
                    msg = f"Hello, It looks like your at Pacificon. I saw a packet from you directly. We are using a special event settings at Pacificon, You can get them here: https://www.pacificon.org/events/meshtastic"
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)

                    except Exception as e:
                        logger.info(f"Failed to send message: {e}")

                    msg = f"The rest of the SF Bay area uses Medium Fast. IF you would like to join our mesh after Pacificon, check us out at https://bayme.sh "
                    try:
                        interface.sendText(msg, destinationId=pFrom, wantAck=True, wantResponse=True, channelIndex=0)

                    except Exception as e:
                        logger.error(f"Failed to send message: {e}")
                else:
                    logger.info(f"Not a 0-hop message or node already in database. Ignoring")
    else:
        logger.info("Recieved a packet, but we couldn't decode it")
       
def onConnection(interface, topic=pub.AUTO_TOPIC):  # called when connection is established
    logger.info(f"Connected to radio. My node ID: {interface.myInfo.my_node_num} (0x{interface.myInfo.my_node_num:x})")
    logger.info("Waiting for messages")

# Subscribe to connection and receive events
pub.subscribe(onReceive, "meshtastic.receive")
pub.subscribe(onConnection, "meshtastic.connection.established")

# Initialize serial interface
try:
    interface = meshtastic.serial_interface.SerialInterface(devPath='/dev/meshtastic-lf')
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