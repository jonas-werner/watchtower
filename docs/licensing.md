# Licensing and distribution

Watchtower's original code is licensed under the [GNU Affero General Public License, version 3 only](../LICENSE). Its SPDX identifier is `AGPL-3.0-only`.

If you modify Watchtower and let users interact with the modified version over a network, provide a prominent way for those users to obtain its corresponding source at no charge. The sidebar contains a source link in `app/static/index.html`. For a modified deployment, point it to the source for the version you run, including the changes and build instructions. Keep private runtime data, credentials and recordings out of the source distribution. See section 13 of the [license](../LICENSE).

## Components

- The bundled go2rtc browser player includes its [MIT notice](../app/static/vendor/go2rtc-LICENSE). Preserve that notice when distributing the player. The streaming server runs as a separate go2rtc container.
- The optional detector imports Ultralytics and loads YOLO weights supplied by the operator. [Ultralytics licensing](https://www.ultralytics.com/license) describes its AGPL-3.0 and enterprise options. Review both the code and weights for the intended distribution. A separate container or an optional profile alone does not settle those obligations.
- The Docker builds install FFmpeg, Python packages and operating system libraries. Distributing built images requires reviewing the actual packages, notices and build configuration. See [FFmpeg's legal guidance](https://ffmpeg.org/legal.html).
