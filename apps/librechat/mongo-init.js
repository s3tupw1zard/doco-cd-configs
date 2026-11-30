// Runs only on a new MongoDB volume; never rotates an existing user's password.
const password = process.env.MONGO_APP_PASSWORD;
if (!password) throw new Error("MONGO_APP_PASSWORD is required");
db.getSiblingDB("LibreChat").createUser({
  user: "librechat",
  pwd: password,
  roles: [{ role: "readWrite", db: "LibreChat" }],
});
