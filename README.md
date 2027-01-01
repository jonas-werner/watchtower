# Watchtower

Watchtower gives inexpensive RTSP security cameras a shared web dashboard, a searchable recording archive and features like package detection and daily timelapses. It runs in Docker containers on your own server. You can watch live video and manage recordings locally without a camera vendor subscription.

Register each camera once, then choose what you want it to do. You might want delivery alerts at the front door, a way to find clips of cars in the driveway and a daytime timelapse of the garden.

[Quick start](#quick-start) · [Recordings](#recordings) · [Detection and timelapses](#detection-and-timelapses) · [Operations](docs/operations.md) · [License](#licensing)

| Live cameras | Recording archive |
| --- | --- |
| [![Four live views with muted previews and HD controls](docs/images/live.png)](docs/images/live.png) | [![Recording archive with camera, date and object filters](docs/images/recordings.png)](docs/images/recordings.png) |

The screenshots use sample data and blurred previews. Select an image for a larger view.

## What can I do with my camera?

| I want to… | How it works |
| --- | --- |
| Watch several cameras at once | Watchtower plays RTSP streams in a muted grid. Open **HD** for a single camera with audio where supported. |
| Keep event recordings | You choose which events trigger recording in your camera’s settings. Watchtower receives the resulting MP4 clips and files them by camera and date. |
| Find a particular event | Browse recordings by day, filter by detected objects such as people or cars, and star clips you want to keep. Object detection runs locally with a separate model download. |
| Know when a package arrives | Watchtower compares the delivery area before and after an event. It uses AWS Rekognition to check possible deliveries and can send a notification through ntfy. |
| See a day in a few minutes | Watchtower takes snapshots on a schedule and combines them into a daily timelapse. |

**Check your camera's capabilities.** RTSP provides the live video feed. For event recordings, the camera or an existing recorder needs to produce MP4 clips. Watchtower includes an FTP receiver and an importer for those clips. It can also browse an existing archive. Watchtower doesn't continuously record the RTSP feed.

The project began with a few inexpensive Reolink cameras and an old laptop with a broken screen. [Read how the original system and its delivery detector came together](https://jonamiki.com/posts/security-camera-system/).

## Quick start

You'll need a server on your trusted local network, Python 3.11 or newer, Docker with Compose v2.24 or newer, and the RTSP address of a camera. If your camera offers a choice of codecs, H.264 works in a wide range of browsers.

### Start the dashboard

From the project root, replace `192.0.2.10` with your server's LAN address. These commands create the local configuration and start the web application and the go2rtc streaming server.

```sh
python3 scripts/initialize.py --host-ip 192.0.2.10
docker compose up -d --build web stream
```

Allow TCP port 8000 for the dashboard and TCP and UDP port 8555 for WebRTC on your trusted network. To change the web port or set the local timezone for schedules, edit `WEB_PORT` or `TZ` in the generated `.env` file and repeat the Compose command. The default timezone is UTC.

Initialization leaves existing installations untouched. If you're upgrading, follow the [upgrade and recovery guide](docs/operations.md) before starting new images.

### Pair your browser and register a camera

1. Open `http://192.0.2.10:8000` in your browser, substituting your server's address.
2. On the **server running Docker**, open a terminal in the Watchtower project folder (the one containing `compose.yaml`). Use the same account you used to run the installer. The installer saves the code on the host, so you don't need to enter a container.

   ```sh
   cat .runtime/initial-pairing-code
   ```

3. Copy the code from the terminal into the pairing screen in your browser. Keep it private. It grants administrator access, works once and expires 24 hours after installation.
4. Open **System settings → Add camera**. Enter the main RTSP or RTSPS address and, if available, the lower-resolution substream address. Enter the camera credentials separately.
5. Use **Test connection** to check that Watchtower can retrieve a frame. Select **Register camera** to save the camera. You'll return to **System settings**, where the camera now has an **Archive ID** and its own settings.

### Choose what to enable

Open **Live cameras** whenever you want to watch. Select **HD** for the main stream. If your camera supplies audio and the browser starts playback muted, use the volume control. A successful connection test confirms that a frame arrived, but live playback also depends on browser codec support.

Start the [recording tools](#recordings) or [detection and timelapse tools](#detection-and-timelapses) you want on the server with Docker Compose. Each tool is included with Watchtower. In **System settings**, use the gear beside each camera to choose its **Delivery detection**, **Object detection** and **Timelapse** settings. For example, you can enable timelapses for the garden while keeping delivery detection exclusive to the front door.

## Recordings

### Collect new clips

Choose what triggers a recording in the camera’s own settings. For example, some Reolink cameras let you record on any motion or limit recording to people, vehicles or animals. The available triggers depend on the camera model.

Configure the camera to save MP4 clips, then choose how they reach Watchtower.

- **Your camera supports FTP.** Follow the [FTP setup guide](docs/operations.md#receive-camera-uploads-by-ftp) to give each camera its own upload folder and credentials. Run the included `ftp` receiver and `ingest` importer. Use FTP only on an isolated camera network because it sends credentials and video unencrypted.
- **You already collect clips on the server.** [Connect the importer to your upload folders](docs/operations.md#ingest-an-existing-upload-queue) and run `ingest` on its own.

In both cases, match each upload folder to the camera's **Archive ID** using `CAMERA_NAMES` in `.env`. The importer waits for each upload to finish before moving it into the archive. Trigger a test event and check that the clip appears under the right camera in **Recordings**.

### Browse an existing archive

Set `LEGACY_ROOT` in `.env` to the archive root and recreate the web container with the quick start Compose command. The default is `./.runtime/legacy`. The web application reads this directory through a read-only mount.

For example, a recording from a camera with the archive identifier `ExampleCam` would have this path relative to the archive root.

```text
recordings/ExampleCam/2025/01/02/ExampleCam-2025-01-02-12-30-00.mp4
```

For cameras registered through the dashboard, use the generated **Archive ID** in place of `ExampleCam`. Once Watchtower has indexed the files, open **Recordings** to browse by camera or day. Choose **Download** to save the original MP4.

### Keep important clips and manage disk space

Star a recording to keep a separate copy under `.runtime/state/protected`. Watchtower writes the copy to disk and checks its SHA-256 digest before marking it protected. Unstarring a clip makes the separate copy eligible for removal after 24 hours. Keep independent backups of valuable footage.

The optional [retention tool](docs/operations.md#retention) frees space by deleting old media. It starts in dry-run mode so you can see what it would remove. Test paths, camera mappings, permissions and cleanup rules on disposable data before enabling writes. Run only one importer per upload queue and one retention process per archive.

## Detection and timelapses

One Docker Compose profile, `detector`, runs the background processing for all three features. The first build downloads PyTorch and other dependencies. The worker runs on the CPU and uses FFmpeg for video processing.

```sh
docker compose --profile detector up -d --build
```

Only local object detection and recording classification need the YOLO model. You can use timelapses and delivery detection without downloading it.

### Object detection

Obtain compatible YOLOv8s weights from a trusted upstream release, verify their origin and [license terms](docs/licensing.md), and save them as `.runtime/models/yolov8s.pt`. The repository does not include model weights.

To find recordings of people or vehicles, turn on **Object detection** in the camera's settings and choose the categories you care about. Watchtower checks the full image locally. It samples frames from recordings, so brief appearances can be missed.

### Timelapses

In the camera's **Timelapse** settings, turn on **Timelapse capture** and choose a capture interval and a start and end time. Watchtower saves frames from the camera's substream and combines each completed day into a video you can watch under **Timelapses**.

Schedules follow the server timezone. For overnight capture, choose an end time earlier than the start time. Set both times to the same value for all-day capture.

### Delivery detection

This experimental feature looks for a change in a selected part of the picture, such as the doorstep. It compares the beginning and end of each new, completed recording. If something appears to have changed, it sends a JPEG crop of the area, including some surrounding context, to AWS Rekognition. It may send a second image for comparison.

**AWS calls are off by default and may incur charges.** To try delivery detection on one camera, first confirm that new recordings are arriving, then follow these steps.

1. Register AWS credentials under **System settings → AWS Rekognition**. The [example policy](examples/aws-rekognition-policy.json) shows the permission Watchtower uses.
2. In `.env`, change `PARCEL_TRIAL_CALL_LIMIT` from `0` to a positive number of calls you're willing to allow. The daily and monthly limits default to 20 and 100 calls.
3. Run the detector Compose command again to apply the change.
4. Turn on **Delivery detection** in the camera's settings. Draw a rectangle around the delivery area and select **Save delivery zone**.

### Delivery review

Use reviews to track confirmed deliveries and see how often alerts are false alarms. For example, if the before and after images repeatedly show a moving branch near the edge of the picture, you can adjust the delivery zone to leave it out.

In **Delivery detection**, administrators can compare the images and mark each alert **This was a delivery** or **Not a delivery**. **Reset review** clears the label. Reviewing alerts is optional. Labels update the local summary without training the detector or sending images to AWS.

![Delivery review with a 30-day summary and an illustrated parcel appearing on a doorstep](docs/images/deliveries.png)

Choose **7, 30 or 90 days** to see how often the alerts you reviewed were correct. In the example above, 12 of 13 reviewed alerts were deliveries, giving **92.3% precision**. The two unreviewed alerts don't count toward precision. A dash means no one has reviewed any alerts in that period.

The summary uses the alert creation date and the latest review of each alert across all pages. It can't tell you how many deliveries the detector missed.

### Delivery notifications

To receive alerts through ntfy, set `DELIVERY_NTFY_TOPIC` in `.runtime/ntfy.env` and recreate the detector. Choose a trusted destination and protect the topic. The default server is `https://ntfy.sh`. Set `NTFY_URL` to use another server.

Alerts include the camera name and labels. To attach an image, set `NTFY_INCLUDE_IMAGE=1`. To include a link that may reveal a local address, set both `NTFY_INCLUDE_LINK=1` and `DELIVERY_WEB_BASE_URL`. Recreate the detector after changing these settings.

## Privacy and access

- **Network access.** Keep the HTTP dashboard on a trusted LAN and the streaming management interface internal. For remote access, use a VPN or an authenticated HTTPS endpoint.
- **Sharing access.** In **System status → Device access**, create a pairing code for another browser before signing out of your last administrator device. New invitations default to Viewer. Viewers can watch and download footage. Administrators can also manage cameras, change settings and pair devices. See [device access and recovery](docs/operations.md#device-access).
- **Removing a camera.** Deregistration stops live access and disables the camera's features. Watchtower keeps the configuration, credentials and archived footage so you can restore the camera.

### Backups and maintenance

Keep `.runtime/`, `.env` and backups private. The database can contain camera addresses, credentials, service keys, session metadata and event history. Watchtower encrypts the camera registry and AWS credentials in SQLite with [Fernet](https://cryptography.io/en/latest/fernet/). Keep a separate, protected backup of `.runtime/credentials.key`. Losing it can make saved credentials unrecoverable. Restrict filesystem access to media, metadata, imported stream configuration and environment files as well.

The optional [maintenance profile](docs/operations.md#storage-and-backup) creates daily metadata backups and removes expired evidence. To stop Watchtower and all its optional containers, run `docker compose --profile "*" stop`.

## Development

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest numpy opencv-python-headless
.venv/bin/python -m pytest -q tests
```

Tests use synthetic fixtures and temporary files. For the browser tests install Playwright with `.venv/bin/python -m pip install 'playwright>=1.48'` and run `.venv/bin/python -m playwright install chromium` if system Chromium is unavailable. Rerun pytest. Without Playwright, pytest skips the browser module.

## Licensing

Watchtower is distributed under the [GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`). The bundled go2rtc browser player retains its [MIT license](app/static/vendor/go2rtc-LICENSE). See [licensing and distribution](docs/licensing.md) for third-party components and model weights.
