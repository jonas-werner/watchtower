FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    vsftpd \
    procps \
    && rm -rf /var/lib/apt/lists/*

# vsftpd expects config here on Debian; secure_chroot_dir must exist
RUN mkdir -p /etc/vsftpd /var/ftp /var/log /var/run/vsftpd/empty
# PAM pam_shells.so requires the user's shell to be in /etc/shells; our FTP users use nologin
RUN echo '/usr/sbin/nologin' >> /etc/shells

COPY vsftpd.conf /etc/vsftpd/vsftpd.conf
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Passive port range (must match vsftpd.conf)
EXPOSE 21 21100-21110

VOLUME /var/ftp

ENTRYPOINT ["/entrypoint.sh"]
