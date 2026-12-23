import { CommandCenter } from "@/components/CommandCenter";

export default function HomePage() {
  // Live data is fetched in the browser, with the visitor's own passkey session. The server must not
  // fetch it with a token of its own: it would render the factory to whoever opened the page.
  return <CommandCenter />;
}
