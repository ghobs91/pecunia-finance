# Backup sidecar image: the stock postgres client tools plus openssl, which
# the plain image does not ship. Nothing else is added, and no application
# code is copied in — this container can only read the database.
FROM postgres:16-alpine

RUN apk add --no-cache openssl
