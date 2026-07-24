FROM alexxit/go2rtc:1.9.14

COPY entrypoint.py /usr/local/bin/camai-go2rtc-entrypoint.py

ENTRYPOINT ["/sbin/tini", "--"]
CMD ["python3", "/usr/local/bin/camai-go2rtc-entrypoint.py"]
