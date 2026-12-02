// The AI assistant's reset, run by mongosh against LibreChat's database (MONGO_URI). At start it empties the accounts and
// the conversations: LibreChat keeps each person under the id Access Management gave them, and a domain made again gives
// new ids, so the accounts of the last run would refuse the sign-in. Then it answers, for the demo terminal's reset-demo:
//
//     GET  /health          ok once the start is done
//     POST /chats/reset     empties the conversations, and keeps the accounts and their sessions: nobody signs in again
//
// A POST needs the header X-Admin-Token: ADMIN_TOKEN. Each answer is one line of text.
const http = require("http");

const ACCOUNTS = ["users", "sessions", "tokens"];
const CHATS = ["conversations", "messages", "conversationtags", "sharedlinks"];
const token = process.env.ADMIN_TOKEN || "";
const port = Number(process.env.HTTP_PORT || "8000");
const library = db.getSiblingDB(process.env.LIBRECHAT_DATABASE || "librechat");
let ready = false;

async function empty(collections) {
  let removed = 0;
  for (const name of collections) {
    removed += (await library.getCollection(name).deleteMany({})).deletedCount;
  }
  return removed;
}

function answer(response, status, text) {
  response.writeHead(status, { "Content-Type": "text/plain; charset=utf-8" });
  response.end(text + "\n");
}

http.createServer(async (request, response) => {
  try {
    if (request.method === "GET" && request.url === "/health") {
      return ready ? answer(response, 200, "ok") : answer(response, 503, "starting");
    }
    if (request.method === "POST" && request.url === "/chats/reset") {
      if (!token || request.headers["x-admin-token"] !== token) {
        return answer(response, 401, "Refused: the admin token is missing or wrong");
      }
      await empty(CHATS);
      return answer(response, 200, "AI assistant: every conversation emptied, everyone stays signed in.");
    }
    answer(response, 404, "Not found");
  } catch (e) {
    answer(response, 502, "Not done: " + e.message);
  }
}).listen(port);

empty(ACCOUNTS.concat(CHATS)).then(() => {
  ready = true;
  print(`AI assistant reset: accounts and conversations emptied; listening on ${port}`);
});

while (true) {
  sleep(60000);   // the shell stays up for the server: its script ends otherwise
}
