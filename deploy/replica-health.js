// A new data volume has no replica set configuration. Only initialize in that state.
const hello = db.hello();
if (hello.isWritablePrimary && hello.setName === "rs0") {
  quit(0);
}
if (hello.isreplicaset && !hello.setName) {
  db.adminCommand({
    replSetInitiate: {
      _id: "rs0",
      members: [{ _id: 0, host: "mongodb:27017" }],
    },
  });
}
quit(1);
