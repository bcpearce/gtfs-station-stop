#!/usr/bin/sh
set -e

WORKDIR="./src/gtfs_station_stop/proto"
PYTHON="${PYTHON:-python}"

mkdir -p $WORKDIR
curl -o $WORKDIR/nyct-service-status.proto \
  "https://raw.githubusercontent.com/OneBusAway/onebusaway-gtfs-realtime-api/master/src/main/proto/com/google/transit/realtime/gtfs-realtime-service-status.proto"
cp vendor/gtfs-realtime.proto $WORKDIR/gtfs-realtime.proto
sed -i 's|import "com/google/transit/realtime/gtfs-realtime.proto";|import "gtfs-realtime.proto";|' $WORKDIR/nyct-service-status.proto

${PYTHON} -m grpc.tools.protoc \
  -I=$WORKDIR \
  --python_betterproto2_out=$WORKDIR \
  gtfs-realtime.proto \
  nyct-service-status.proto
