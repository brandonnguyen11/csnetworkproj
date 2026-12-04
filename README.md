# CS/CE 4390 Project: HTTP Server and Client

This project is a small HTTP/1.0 system written in Python 3. It has three parts: a file server, a set of client functions (one per HTTP method), and an interactive menu that sits on top of those functions. All networking goes through the plain `socket` module, with `threading` for concurrency. I didn't use any HTTP library (`http.server`, `http.client`, `urllib`, `requests` and so on), so every request and reply is built and parsed by hand.

## 1. How the code is organized

```
server.py          Part 1: the HTTP/1.0 server
client.py          Part 2: client functions, and Part 3: the menu and single-command mode
test_project.py    Automated checks for every test case in Section 6, plus the bonuses
server_files/      Server root: notes.txt, index.html, data.json, images/cat.png, private/secret.txt
client_files/      The client's local folder: my_notes.txt, upload.png (downloads also land here)
.gitattributes     Keeps git from changing line endings in the sample files
```

### server.py (Part 1)

The main thread does one job: it binds the port, prints `Listening on port N`, and loops on `accept()`. Each accepted connection is handed to a new daemon thread, which runs `handle_connection()`. That worker reads the request, sends one reply, closes the socket and prints a log line. If anything unexpected goes wrong inside a worker, it is turned into a `500` reply, so one bad request can't take the server down.

The main pieces are:

| Function | What it does |
|---|---|
| `read_head()` | Calls `recv()` in a loop until it sees `\r\n\r\n`, since one `recv()` can return part of a request. Anything after the blank line is the start of the body. |
| `parse_head()` | Splits the request line into method, path and version. Anything other than exactly three parts gets `400`. Headers go into a dictionary with lowercase names, so lookups ignore case. |
| `read_body()` | For POST and PUT, reads exactly `Content-Length` bytes and keeps them as raw bytes. A missing or non-numeric `Content-Length` gets `400`. |
| `resolve()` | Decodes `%XX` escapes, joins the path onto `server_files/` and runs `os.path.realpath()` on the result. If the real path ends up outside the root, or inside `private/`, the reply is `403`. |
| `do_get()`, `do_post()`, `do_put()`, `do_delete()` | One handler per method. HEAD reuses `do_get()` and skips the body. Files are streamed in 64 KB chunks. A folder returns a sorted plain-text listing, and sub-folder names end in `/`. |
| `lock_for()`, `atomic_write()` | Each file path gets its own `threading.Lock`, so two threads never write the same file at once. An upload is written to a temporary file first and then moved into place with `os.replace()`, so a reader never sees a half-written file. Missing parent folders are created. |
| `send_head()`, `send_response()`, `send_error()` | Write the status line and the required headers: `Date`, `Server`, `Content-Type` (chosen from the file extension), `Content-Length` and `Connection: close`. Every error reply has a short plain-text body, such as `404 Not Found: /cat.png does not exist`. |

### client.py (Parts 2 and 3)

Part 2 is the five functions `http_get(host, port, path)`, `http_head(host, port, path)`, `http_post(host, port, path, local_file)`, `http_put(host, port, path, local_file)` and `http_delete(host, port, path)`. They all call `_send_request()`, which opens a socket, writes the request text by hand (for example, `GET /notes.txt HTTP/1.0\r\nHost: localhost:8080\r\n\r\n`), reads until the server closes the connection, and splits the headers from the body at `\r\n\r\n`.

Each function returns a dictionary with these keys: `ok`, `status`, `reason`, `status_line`, `headers`, `raw_headers`, `body`, `saved_to` and `error`. None of them print anything. If the server can't be reached, or a local file is missing, the function fills in `error` and returns normally instead of raising. `http_get` also saves a successful file download into `client_files/`.

Part 3 is `run_single_command()` (command-line mode) and `run_menu()` (the interactive menu). These are the only places that print. Every menu action calls one of the Part 2 functions. Bad input, such as an unknown option, an empty path or a missing local file, prints a message and goes back to the menu. The menu loop also catches any unexpected exception, so it keeps running.

The layers connect like this:

```
menu / command line  ->  http_get(), http_put(), ...  ->  _send_request()  ->  TCP socket
    ->  server worker thread  ->  server_files/
```

## 2. How to run

You need Python 3.8 or newer. There is nothing to compile or install. Run every command from the project folder.

On Windows the interpreter is usually `python`. On macOS and Linux it is usually `python3`, so swap that in below if needed.

```bash
python server.py 8080                      # start the server (Ctrl+C to stop)
python server.py 8080 --rate-limit 0       # same, with rate limiting turned off

python client.py localhost 8080            # interactive menu
python client.py localhost 8080 GET    /notes.txt
python client.py localhost 8080 HEAD   /images/cat.png
python client.py localhost 8080 POST   /new.txt   my_notes.txt
python client.py localhost 8080 PUT    /notes.txt my_notes.txt
python client.py localhost 8080 DELETE /new.txt
python client.py localhost 8080 FLOOD  /notes.txt 150    # rate-limit demo (bonus)

python test_project.py                     # run all of the Section 6 checks
```

The last argument, `local-file`, is a file name inside `client_files/`. In single-command mode the client prints the status line and headers. After that, it prints the body if it is text, or tells you where the file was saved if it is binary.

## 3. Test results (Section 6)

### 3.1 Automated run

`test_project.py` starts its own copy of the server on a free port, runs every case from Section 6 through the Part 2 functions (and through raw sockets for the malformed requests), and then deletes the files it created.

```
$ python test_project.py
[PASS] GET /notes.txt status                                expected 200          got 200
[PASS] GET /notes.txt content matches                       expected True         got True
[PASS] GET /images/cat.png status                           expected 200          got 200
[PASS] GET /images/cat.png bytes match                      expected True         got True
[PASS] GET /images/cat.png Content-Type                     expected image/png    got image/png
[PASS] GET /index.html Content-Type                         expected text/html    got text/html
[PASS] GET / status                                         expected 200          got 200
[PASS] GET / lists images/ and notes.txt                    expected True         got True
[PASS] GET /images/ listing                                 expected ['cat.png']  got ['cat.png']
[PASS] HEAD /images/cat.png status                          expected 200          got 200
[PASS] HEAD Content-Length == file size                     expected 649          got 649
[PASS] HEAD body is empty                                   expected 0            got 0
[PASS] GET /missing.txt                                     expected 404          got 404
[PASS] GET /private/secret.txt                              expected 403          got 403
[PASS] GET /private/anything                                expected 403          got 403
[PASS] GET /../server.py                                    expected 403          got 403
[PASS] GET /images/../../secret                             expected 403          got 403
[PASS] GET /images/../private/secret.txt                    expected 403          got 403
[PASS] POST /test_new.txt (1st)                             expected 201          got 201
[PASS] POST /test_new.txt (2nd)                             expected 409          got 409
[PASS] POST did not change existing file                    expected True         got True
[PASS] PUT /test_put.txt (new)                              expected 201          got 201
[PASS] PUT /test_put.txt (replace)                          expected 200          got 200
[PASS] PUT replaced content                                 expected True         got True
[PASS] PUT into new sub-folders                             expected 201          got 201
[PASS] Raw 'HELLO'                                          expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] Raw 'GET /notes.txt' (2 parts)                       expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT without Content-Length                           expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT with Content-Length: abc                         expected HTTP/1.0 400 Bad Request got HTTP/1.0 400 Bad Request
[PASS] PUT to a folder path                                 expected 400          got 400
[PASS] DELETE a folder                                      expected 400          got 400
[PASS] DELETE /test_delete.txt (1st)                        expected 200          got 200
[PASS] DELETE /test_delete.txt (2nd)                        expected 404          got 404
[PASS] DELETE /private/secret.txt                           expected 403          got 403
[PASS] private/secret.txt still exists                      expected True         got True
[PASS] Raw 'BREW /notes.txt HTTP/1.0'                       expected HTTP/1.0 501 Not Implemented got HTTP/1.0 501 Not Implemented
[PASS] 2 concurrent 20 MB downloads both correct            expected True         got True
       (both finished in 0.06s)
[PASS] Fast client served while slow client stalls          expected 200          got 200
       (fast client took 0.001s)
[PASS] Bonus: server sends visitor cookie / visit count     expected True         got True
[PASS] Bonus: rate limit 20/min -> 20x200 then 429s         expected (20, 10)     got (20, 10)

40/40 checks passed
```

Two of these checks are worth explaining. For the concurrency test, the script writes a random 20 MB file, downloads it from two threads at the same time, and compares both copies with the original byte for byte. For the slow-client test, it opens a connection, sends half a request and then stops. A second client still gets its reply right away, because every connection has its own thread.

### 3.2 Single-command mode

This is real terminal output. I removed the `Date` lines, and `...` marks headers that I cut to save space.

GET a text file and an image (200):

```
$ python client.py localhost 8080 GET /notes.txt
HTTP/1.0 200 OK
Server: UTD-CS4390-PyHTTP/1.0
Content-Type: text/plain
Content-Length: 109
Connection: close
X-Visit-Count: 1
Set-Cookie: visitor_id=16976abd0b0240e0a26149a8ead41f1e; Path=/

Hello from the CS/CE 4390 HTTP server!
This is a plain text file served over raw TCP sockets using HTTP/1.0.
Saved to client_files/notes.txt (109 bytes)

$ python client.py localhost 8080 GET /images/cat.png
HTTP/1.0 200 OK
Content-Type: image/png
Content-Length: 649
...
Saved to client_files/cat.png (649 bytes)
```

GET `/` and a sub-folder (200, plain-text listing):

```
$ python client.py localhost 8080 GET /
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 48
...
data.json
images/
index.html
notes.txt
private/

$ python client.py localhost 8080 GET /images/
HTTP/1.0 200 OK
Content-Type: text/plain
Content-Length: 8
...
cat.png
```

HEAD an existing file (200, headers only, correct `Content-Length`):

```
$ python client.py localhost 8080 HEAD /images/cat.png
HTTP/1.0 200 OK
Server: UTD-CS4390-PyHTTP/1.0
Content-Type: image/png
Content-Length: 649
Connection: close
```

GET a missing file (404), a private file (403) and paths outside the root (403):

```
$ python client.py localhost 8080 GET /missing.txt
HTTP/1.0 404 Not Found
404 Not Found: /missing.txt does not exist

$ python client.py localhost 8080 GET /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder

$ python client.py localhost 8080 GET /../server.py
HTTP/1.0 403 Forbidden
403 Forbidden: /../server.py is outside the server root

$ curl -v --path-as-is http://localhost:8080/images/../../secret
< HTTP/1.0 403 Forbidden
403 Forbidden: /images/../../secret is outside the server root
```

The `--path-as-is` flag matters here. Without it, curl cleans up the `..` segments itself before sending the request, and the server never sees them.

POST twice (201, then 409) and PUT twice (201, then 200):

```
$ python client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 201 Created
201 Created: /new.txt (66 bytes)
$ python client.py localhost 8080 POST /new.txt my_notes.txt
HTTP/1.0 409 Conflict
409 Conflict: /new.txt already exists (use PUT to replace it)

$ python client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 201 Created
201 Created: Created /put_test.png (7858 bytes)
$ python client.py localhost 8080 PUT /put_test.png upload.png
HTTP/1.0 200 OK
200 OK: Replaced /put_test.png (7858 bytes)
```

A broken request line (400) and an unknown method (501). These were sent with `nc`, which isn't installed on Windows by default. `test_project.py` sends the same raw bytes and checks the same replies, so it works as a substitute there.

```
$ printf "HELLO\r\n\r\n" | nc localhost 8080
HTTP/1.0 400 Bad Request
Content-Type: text/plain
Content-Length: 48
Connection: close

400 Bad Request: malformed request line 'HELLO'

$ printf "BREW /notes.txt HTTP/1.0\r\n\r\n" | nc localhost 8080
HTTP/1.0 501 Not Implemented
501 Not Implemented: method BREW is not supported
```

DELETE twice (200, then 404) and DELETE inside `/private/` (403):

```
$ python client.py localhost 8080 DELETE /new.txt
HTTP/1.0 200 OK
200 OK: Deleted /new.txt
$ python client.py localhost 8080 DELETE /new.txt
HTTP/1.0 404 Not Found
404 Not Found: /new.txt does not exist
$ python client.py localhost 8080 DELETE /private/secret.txt
HTTP/1.0 403 Forbidden
403 Forbidden: /private/secret.txt is in a private folder
```

Since the server speaks real HTTP, curl works against it too:

```
$ curl -v http://localhost:8080/notes.txt
> GET /notes.txt HTTP/1.1
> Host: localhost:8080
< HTTP/1.0 200 OK
< Date: Fri, 27 Nov 2026 00:41:40 GMT
< Server: UTD-CS4390-PyHTTP/1.0
< Content-Type: text/plain
< Content-Length: 109
< Connection: close
Hello from the CS/CE 4390 HTTP server!
```

### 3.3 Interactive menu

The menu is printed again after every action. I left those repeats out below. The notes in parentheses after some choices describe what I typed at the prompts that followed.

```
===== HTTP File Client  (connected to localhost:8080) =====
  1. List files on server
  2. Download a file           (GET)
  3. Show file information     (HEAD)
  4. Upload a new file         (POST)
  5. Upload and replace a file (PUT)
  6. Delete a file             (DELETE)
  7. List my local files
  8. Rate-limit test           (many quick requests)
  0. Quit
Choose an option: 1
Folder to list [/]: /images
200 OK: 1 item(s) in /images/
   cat.png
Choose an option: 2
Remote path (e.g. /notes.txt): /notes.txt
200 OK: Saved to client_files/notes.txt (109 bytes)
Choose an option: 3
Remote path (e.g. /notes.txt): /images/cat.png
200 OK: information for /images/cat.png
   Type:   image/png
   Size:   649 bytes
Choose an option: 4      (local my_notes.txt -> /menu_demo.txt)
201 Created: Created /menu_demo.txt on server (66 bytes)
Choose an option: 4      (same again)
Error 409: /menu_demo.txt already exists (use PUT to replace it)
Choose an option: 5      (local upload.png -> /menu_demo.txt)
200 OK: Replaced /menu_demo.txt on server (7,858 bytes)
Choose an option: 6      (/menu_demo.txt, confirmed with y)
200 OK: Deleted /menu_demo.txt
Choose an option: 6      (same again)
Error 404: /menu_demo.txt does not exist
Choose an option: 4
Local file name (inside client_files/): not_here.txt
Error: client_files/not_here.txt does not exist (use option 7 to see your files).
Choose an option: 2
Remote path (e.g. /notes.txt):
Error: the remote path cannot be empty.
Choose an option: 9
Unknown option '9'. Please enter a number from 0 to 8.
Choose an option: 7
4 file(s) in client_files/:
   cat.png                                           649 bytes
   my_notes.txt                                       66 bytes
   notes.txt                                         109 bytes
   upload.png                                      7,858 bytes
Choose an option: 0
Goodbye!
```

### 3.4 Server log (optional, Section 2.8)

```
Listening on port 8080
[2026-11-26 18:42:18] 127.0.0.1:51205  "GET /notes.txt"  200  109 bytes
[2026-11-26 18:42:18] 127.0.0.1:51207  "GET /missing.txt"  404  43 bytes
[2026-11-26 18:42:18] 127.0.0.1:51209  "HELLO"  400  48 bytes
[2026-11-26 18:42:18] 127.0.0.1:51211  "HEAD /notes.txt"  200  0 bytes
   ... (FLOOD demo: 97 more 200s) ...
[2026-11-26 18:42:18] 127.0.0.1:51407  "HEAD /notes.txt"  429  0 bytes
   ... (51 more 429s) ...
^C
Shutting down...
Saved 1 visitor record(s) to visitors.json
```

The byte count in each line is the size of the body that was sent. That's why HEAD requests show 0.

## 4. Bonus features

### Visitor tracking with cookies

When a request arrives without a `visitor_id` cookie the server recognizes, the reply includes `Set-Cookie: visitor_id=<random UUID>; Path=/`. Every reply also carries an `X-Visit-Count: N` header. For each visitor, the server keeps the first visit time, the visit count, the last visit time and the last IP address. It writes this to `visitors.json` when it shuts down (on Ctrl+C or SIGTERM) and reads it back on startup.

The client saves its cookie in `.client_cookies.json` and sends it with every request, so the count keeps going across client runs and server restarts. Browsers and `curl -b/-c` behave the same way. Here is a sample `visitors.json`:

```json
{
  "002d621b5fcb4ed4a4c05d064ac36bb4": {
    "first_visit": "2026-11-26 18:42:18",
    "visits": 100,
    "last_visit": "2026-11-26 18:42:18",
    "last_ip": "127.0.0.1"
  }
}
```

### Rate limiting

The limit is 100 requests per client IP in any 60-second window (a sliding window, not a fixed one-minute bucket). You can change it with `--rate-limit N`, and `--rate-limit 0` turns it off. A request over the limit gets `429 Too Many Requests` with a `Retry-After: 60` header.

To see it work, use menu option 8 or the `FLOOD` command, which sends HEAD requests as fast as it can. In the run below, I had already made two requests earlier in the same minute, which is why the limit kicked in at request 99 instead of 101:

```
$ python client.py localhost 8080 FLOOD /notes.txt 150
Sent 150 requests:
  200: 98
  429: 52
Rate limit kicked in at request #99.
```

## 5. Design notes and known limitations

- When a request has more than one problem, the server reports the first one it finds, in this order: a malformed request line (`400`), the rate limit (`429`), an unsupported method (`501`), a missing or invalid `Content-Length` on POST/PUT (`400`), a path outside the root or inside `private/` (`403`), POST/PUT/DELETE on a folder (`400`), and finally the result of the method itself.
- Method names are case-sensitive, as the HTTP spec says, so `get` gets `501`.
- A GET on a folder without a trailing slash, such as `/images`, still returns the listing. That reply carries an extra `X-Directory-Listing: yes` header, which tells the client not to save the listing as a file.
- The folder listing hides the server's own temporary upload files and `.DS_Store`.
- On Windows, file names aren't case-sensitive, so the server compares paths case-insensitively there. `/PRIVATE/secret.txt` gets `403` just like `/private/secret.txt`. Paths containing `:` are also refused on Windows, because drive letters and NTFS stream names (`::$DATA` and similar) could otherwise be used to get around the folder checks.
- Windows won't replace or delete a file while another thread has it open. If a PUT or DELETE hits a file that is still being downloaded, the server retries for up to about one second before giving up with `500`.
- An upload is held in memory until it has been fully received. That's fine for files of the size used here, but a multi-gigabyte upload would need that much RAM. Downloads are streamed, so they don't have this problem.
- The rate limit is per IP address, which means every client on `localhost` shares a single limit. For long manual testing sessions, start the server with `--rate-limit 0`. `test_project.py` starts its own servers, so it isn't affected.
- A connection that sits idle for 30 seconds is closed, so a stalled client can't hold a worker thread forever.
- I'm not aware of any bugs.
