This is a heviliy modified version of [https://github.com/Marx1/Meshtastic-mesh-replier-Local/](https://github.com/OH1KK/Meshtastic-mesh-replier/) 's great bot. 


This is python bot for meshtastic intended to run on raspberry pi. It's primary function is to send DMs to nodes it sees to encourage people to use a specific set of settings, or info about an event.

## What this bot does

This bot listens for a direct (0-hop) message, and auto DMs them two specific messages instructing them how to get on the event mesh, and how to join the the local mesh after the event. It also saves the node ID so it doesn't spam the user.

This was made for Pacificon 2025-26 in San Ramon, CA. The SF Bay area/Sacramento is on Medium Fast, but the bot also runs on Long Turbo and Long Fast to grab any out-of-area/Default config users

## Radio setup
I set my radio up this way to prevent spamming outaide of the physically local mesh:

- max hops 0
- unchecked ok to mqtt
- checked ignore ok to mqtt
- station is Client_Mute
- turned off all telemetry
- set node info to 300 (we want people to see this node name in thier list when they get the DM, and to get the key exchange) This script does do a node exchange, but it's a good idea to blast the node info, and since it's 0-hop, it won't get routed.
- Adjust TX power down as needed to keep it local (10dbm should be more than enough)
- Locate the device indoors.


## AI DISCLOSURE

I DID use AI to help with an update to do node-exchange to ensure it works with 2.7/2.8 code. Otherwise it was all modified by hand.

## Install

Python depencies
````
pip install meshtatic pyserial
````

Start this on your home node.

```
git clone https://github.com/Marx1/Meshtastic-mesh-replier-Local.git
cd Meshtastic-mesh-replier-Local
chmod +x mesh-replier.py
```

## Starting

```
./mesh-replier.py
```

You should see messages

```
Connected to radio. My node ID: 1129887680 (0x4358b7c0)
Waiting for messages
```

and then you should se messages received from radio. There are messages, telemetry, position reports. They are visible on screen as they arrives. Same data is also logged into /tmp/mesh-replier.log

## Usage

This bot automatically responds to any packet it sees directly, that is a zero hop. It could be modified to just respond to a message, but for my use this works. better. 

# Words of warning/Notes

- This bot was written down-and-dirty. it works, and everything is hard coded. 
- If you want to change the text, start looking  at lines 365. 
- If you want to run more than one, you'll need to modify the code to write to two diffrent node dbs (line 39), and select the correct device.
- Do not bug OH1KK about this script. I modified it and cut a lot of thier features out. If you want anything outside of these features, use thier bot.
- Each of the 3 files are just copies that are designed to connect to aliases of serial ports, and keep MF. LF, and LT databases seperate. See below on how I do this.


# How to automate startup/setup aliases for serial port.

For The serial ports, I made udev rules in /etc/udev/rules.d. I called it 99-usb-serial.rules and it contains the following lines:

```
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", ATTRS{serial}=="11111111", SYMLINK+="meshtastic-lf"
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", ATTRS{serial}=="22222222", SYMLINK+="meshtastic-mf"
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", ATTRS{serial}=="33333333", SYMLINK+="meshtastic-ft"
```

Where the serial numbers are, this is the serial numbers of the CP210x chip that is built into my heltec v3's serial adapters. You can gett this via dmesg, or via  "udevadm info -a -n /dev/ttyUSB0 | grep serial"  you can also use any other unique attribute. If you using CP210x you can use the CP210x_LegacyUtilities from Silicon Labs and rename the device, or set a serial.


For autostart, I have this script in my user directory, and use systemd start script located in /etc/systemd/system called meshtasticbot-lt.system etc. These files contain:

```

[Unit]
Description=Meshtastic Bot LT
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/marx1
ExecStart=/home/marx1/.venv/bin/python /home/marx1/Meshtastic-Bot-LT.py
Restart=always
RestartSec=5
User=marx1

[Install]
WantedBy=multi-user.target
```

Make sure to set your username/path correctly., then do the following commands:

```
 systemctl enable meshtasticbot-lt
 systemctl start meshtasticbot-lt
```


To ensure autostart, plug in your meshtastic nodes to the pi, power the pi, and you're done.