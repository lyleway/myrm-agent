//! Minimal blocking HTTP/1.1 client for loopback interop tests: no redirects, raw headers, chunked streaming.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpStream;

use myrm_mobile_core::protocol::http::{HttpHeader, HttpRequestSpec, HttpResponse};
use url::Url;

pub struct TestHttpStream {
    pub status: u16,
    pub headers: Vec<HttpHeader>,
    reader: BufReader<TcpStream>,
    mode: BodyMode,
}

enum BodyMode {
    Length(u64),
    Chunked {
        remaining: usize,
        need_size: bool,
        done: bool,
    },
    Eof,
}

pub fn open_stream(request: &HttpRequestSpec) -> TestHttpStream {
    let url = Url::parse(&request.url).expect("request URL must parse");
    assert_eq!(
        url.scheme(),
        "http",
        "test client only talks plain HTTP loopback"
    );
    let host = url
        .host_str()
        .expect("request URL needs a host")
        .to_string();
    let port = url
        .port_or_known_default()
        .expect("request URL needs a port");
    let mut stream =
        TcpStream::connect((host.as_str(), port)).expect("connect to loopback test server");
    let target = match url.query() {
        Some(query) => format!("{}?{}", url.path(), query),
        None => url.path().to_string(),
    };
    let host_header = match url.port() {
        Some(explicit) => format!("{host}:{explicit}"),
        None => host,
    };
    let mut head = format!(
        "{} {} HTTP/1.1\r\nHost: {host_header}\r\n",
        request.method, target
    );
    for header in &request.headers {
        head.push_str(&format!("{}: {}\r\n", header.name, header.value));
    }
    if let Some(body) = &request.body {
        head.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    head.push_str("Connection: close\r\n\r\n");
    stream
        .write_all(head.as_bytes())
        .expect("write request head");
    if let Some(body) = &request.body {
        stream.write_all(body).expect("write request body");
    }
    stream.flush().expect("flush request");

    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    reader
        .read_line(&mut status_line)
        .expect("read status line");
    let status = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|code| code.parse::<u16>().ok())
        .unwrap_or_else(|| panic!("malformed HTTP status line {status_line:?}"));
    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        reader.read_line(&mut line).expect("read response header");
        let trimmed = line.trim_end_matches(['\r', '\n']);
        if trimmed.is_empty() {
            break;
        }
        if let Some((name, value)) = trimmed.split_once(':') {
            headers.push(HttpHeader {
                name: name.trim().to_string(),
                value: value.trim().to_string(),
            });
        }
    }
    let chunked = headers.iter().any(|header| {
        header.name.eq_ignore_ascii_case("transfer-encoding")
            && header.value.to_ascii_lowercase().contains("chunked")
    });
    let content_length = headers
        .iter()
        .find(|header| header.name.eq_ignore_ascii_case("content-length"))
        .and_then(|header| header.value.trim().parse::<u64>().ok());
    let mode = if chunked {
        BodyMode::Chunked {
            remaining: 0,
            need_size: true,
            done: false,
        }
    } else if let Some(length) = content_length {
        BodyMode::Length(length)
    } else {
        BodyMode::Eof
    };
    TestHttpStream {
        status,
        headers,
        reader,
        mode,
    }
}

impl TestHttpStream {
    pub fn read_some(&mut self, out: &mut [u8]) -> io::Result<usize> {
        if out.is_empty() {
            return Ok(0);
        }
        let TestHttpStream { reader, mode, .. } = self;
        loop {
            match mode {
                BodyMode::Length(remaining) => {
                    if *remaining == 0 {
                        return Ok(0);
                    }
                    let max = out.len().min(*remaining as usize);
                    let read = reader.read(&mut out[..max])?;
                    if read == 0 {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            "body shorter than Content-Length",
                        ));
                    }
                    *remaining -= read as u64;
                    return Ok(read);
                }
                BodyMode::Eof => return reader.read(out),
                BodyMode::Chunked {
                    remaining,
                    need_size,
                    done,
                } => {
                    if *done {
                        return Ok(0);
                    }
                    if *need_size {
                        let mut line = String::new();
                        reader.read_line(&mut line)?;
                        let trimmed = line.trim();
                        let size_text = trimmed.split(';').next().unwrap_or("");
                        let size = usize::from_str_radix(size_text, 16).map_err(|_| {
                            io::Error::new(io::ErrorKind::InvalidData, "bad chunk size")
                        })?;
                        if size == 0 {
                            loop {
                                let mut trailer = String::new();
                                let read = reader.read_line(&mut trailer)?;
                                if read == 0 || trailer.trim().is_empty() {
                                    break;
                                }
                            }
                            *done = true;
                            return Ok(0);
                        }
                        *remaining = size;
                        *need_size = false;
                    }
                    if *remaining > 0 {
                        let max = out.len().min(*remaining);
                        let read = reader.read(&mut out[..max])?;
                        if read == 0 {
                            return Err(io::Error::new(
                                io::ErrorKind::UnexpectedEof,
                                "chunk truncated",
                            ));
                        }
                        *remaining -= read;
                        if *remaining == 0 {
                            let mut crlf = [0u8; 2];
                            reader.read_exact(&mut crlf)?;
                            *need_size = true;
                        }
                        return Ok(read);
                    }
                }
            }
        }
    }

    pub fn read_to_end(&mut self) -> io::Result<Vec<u8>> {
        let mut body = Vec::new();
        let mut buffer = [0u8; 4096];
        loop {
            let read = self.read_some(&mut buffer)?;
            if read == 0 {
                break;
            }
            body.extend_from_slice(&buffer[..read]);
        }
        Ok(body)
    }

    pub fn into_response(mut self) -> HttpResponse {
        let body = self.read_to_end().expect("read complete response body");
        HttpResponse {
            status: self.status,
            headers: self.headers,
            body,
        }
    }
}

pub fn send(request: &HttpRequestSpec) -> HttpResponse {
    open_stream(request).into_response()
}

pub fn send_raw(method: &str, url: &str, body: Option<&[u8]>) -> HttpResponse {
    let request = HttpRequestSpec {
        method: method.to_string(),
        url: url.to_string(),
        headers: Vec::new(),
        body: body.map(|bytes| bytes.to_vec()),
        follow_redirects: false,
    };
    send(&request)
}

pub fn send_json(method: &str, url: &str, value: &serde_json::Value) -> HttpResponse {
    let request = HttpRequestSpec {
        method: method.to_string(),
        url: url.to_string(),
        headers: vec![HttpHeader {
            name: "Content-Type".to_string(),
            value: "application/json".to_string(),
        }],
        body: Some(serde_json::to_vec(value).expect("serialize JSON")),
        follow_redirects: false,
    };
    send(&request)
}
