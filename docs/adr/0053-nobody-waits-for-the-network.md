# ADR-0053: Nobody waits for the network, and a lost question is asked again

- **Status:** accepted
- **Date:** 2026-12-28

## Context

One task handles the keys and the microphone ([ADR-0020](0020-what-the-talk-key-does.md)), and it
waited for every piece of speech to be sent. On a network that goes away without a word, a send does
not fail: it blocks once some seconds of speech have piled up. From then on the talk key did nothing,
the microphone stayed open and speech was thrown away.

A lost connection also lost what the server had not answered yet. Only what was said after the loss
was sent again: half a sentence, or nothing at all, and the user was not told.

## Decision

- **A queue.** What the user says goes into the queue that already covered reconnects
  ([ADR-0014](0014-connect-ahead-of-the-user.md)). One task sends it, in order.
- **A limit on everything that uses the network:** 15 s to connect, 1 s to close, 3 s for a send plus as
  long as what is sent takes to say. The socket itself notices a dead line after 20 s, not 40.
- **A question is asked again.** What the user said last is kept in memory until an answer to it begins.
  If the connection goes first, the start of a sentence is sent again as it was, and a whole question in
  one piece, with a note that it is late. Only once: the question may be what the server stumbles over.
- **Not once an answer has begun.** A tool may have done its work, and the user has heard the start. They
  are told to ask again.
- **A server that says nothing at all for 8 s after a whole turn is left**, and asked again on a new
  connection. In the traces of 131 whole turns it reacted to 120 before the next one was sent: to 95% of
  those within 1.3 s, to the last after 7.7 s. To streamed noise it says nothing, so that does not count.
- **What the user cancels stays cancelled.** The talk key and a closed microphone empty the queue, and
  drop an answer that has not started yet as well as one that has.
- **The talk key shortens the wait** for the next try to connect, to 1 s at the least. A wrong API key is
  not tried again, and the user is told what it is.

## Consequences

- A resumed conversation may contain a question twice, if the server had it after all.
- After a cancelled question, an answer that starts only once the next question is over cannot be told
  from the answer to that one, and is heard. The server stops the older one when the user talks, so
  this needs a server that is slow as well.
- `FakeBackend` can stall and hang, so tests cover this without a network.

## Alternatives

- **A time limit on each send, without a queue:** the key would still be dead for up to that limit, and a
  long interruption on a slow line would need a limit of half a minute.
- **Asking again after an answer has begun:** a tool could run twice.
