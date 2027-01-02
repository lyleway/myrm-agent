//! HTTP-level E2EE protocol: wire constants, request sealing, response opening and SSE framing.

pub mod constants;
pub mod handshake;
pub mod http;
pub mod request;
pub mod response;
pub mod sse;

pub use constants::*;
pub use http::{HttpHeader, HttpRequestSpec, HttpResponse};
pub use request::{build_sealed_request, SealedRequestInput, SealedRequestPlan, TargetOrigin};
pub use response::{open_sealed_response, DecodedEvent, OpenedResponse, ResponseKind};
