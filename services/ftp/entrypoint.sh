#!/bin/bash
set -e

# Create one Linux user per camera from env CAMERA_FTP_CREDENTIALS
# Format: user1:password1,user2:password2,...
# Example: camera1:secret1,camera2:secret2,camera3:secret3,camera4:secret4

FTP_ROOT="${FTP_ROOT:-/var/ftp}"

if [[ -z "${CAMERA_FTP_CREDENTIALS}" ]]; then
  echo "ERROR: CAMERA_FTP_CREDENTIALS is not set. Use format user1:pass1,user2:pass2,..." >&2
  exit 1
fi

IFS=',' read -ra PAIRS <<< "$CAMERA_FTP_CREDENTIALS"
for pair in "${PAIRS[@]}"; do
  IFS=':' read -r user pass <<< "$pair"
  user=$(printf '%s' "$user" | tr -d ' \r\n' | sed -e 's/^"//' -e 's/"$//')
  pass=$(printf '%s' "$pass" | tr -d ' \r\n' | sed -e 's/^"//' -e 's/"$//')
  if [[ ! "$user" =~ ^cam_[a-z0-9_]{1,24}$ || -z "$pass" ]]; then
    echo "Use a cam_ username and a nonempty password for each camera" >&2
    exit 1
  fi

  homedir="${FTP_ROOT}/${user}"
  if ! id "$user" &>/dev/null; then
    useradd --system --home-dir "$homedir" --shell /usr/sbin/nologin --no-create-home "$user"
    echo "Created user: $user"
  fi
  # Use printf so passwords with ! or other special chars are not mangled by shell
  printf '%s:%s\n' "$user" "$pass" | chpasswd
  mkdir -p "$homedir"
  chown "${user}:${user}" "$homedir"
  chmod 755 "$homedir"
  # Reolink cameras upload into an "events" subfolder of their home dir
  mkdir -p "${homedir}/events"
  chown "${user}:${user}" "${homedir}/events"
  chmod 755 "${homedir}/events"
done

# vsftpd requires this directory to exist (secure_chroot_dir); /var/run is often tmpfs in containers
mkdir -p /var/run/vsftpd/empty
chmod 555 /var/run/vsftpd/empty

# Passive mode: advertise the server's IP so cameras can reach the data connection (required in Docker).
# Build final config in /tmp so we can append; trim var in case of CRLF or spaces from .env
PASV="$(echo "${FTP_PASV_ADDRESS}" | tr -d ' \r\n')"
cp /etc/vsftpd/vsftpd.conf /tmp/vsftpd.conf
if [[ -n "$PASV" ]]; then
  echo "pasv_address=$PASV" >> /tmp/vsftpd.conf
  echo "Using pasv_address=$PASV"
else
  echo "FTP_PASV_ADDRESS not set - passive mode may fail (450 errors)"
fi

# Run vsftpd in foreground
exec vsftpd /tmp/vsftpd.conf
