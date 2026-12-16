//! Windows 2.0.60 的目录状态页。独立于游戏日志和本地目录模拟器。
//! 仅显式调用 `new` 才创建监听器。RVA 与返回内容见 `windows_status_oracle.py`。

use super::server_broker_room_provider_handler::ServerBrokerRoomProviderHandler;
use super::server_broker_room_request_handler::ServerBrokerRoomRequestHandler;
use crate::graphwar_server_connection_handler::ServerListener;
use std::io;
use tiny_http::{Request, Response, Server};

#[repr(transparent)]
pub struct ServerBrokerHttpHandler {
    pub server: Server,
}

impl ServerBrokerHttpHandler {
    /// 0xe9360..0xe9521。一次绑定，失败走原版第 12 行的 unwrap。
    pub fn new(port: u16) -> Self {
        Self {
            server: Server::http(format!("0.0.0.0:{port}")).unwrap(),
        }
    }

    /// 0xe95b0。0xe976e 与 0xe9b3c 分别调用空正文和文本响应的具体实例。
    pub fn process<P: ServerListener, R: ServerListener>(
        &self,
        providers: &ServerBrokerRoomProviderHandler<P>,
        requests: &ServerBrokerRoomRequestHandler<R>,
    ) {
        Self::process_with(
            providers,
            requests,
            || self.server.try_recv(),
            |req, body| match body {
                Some(text) => req.respond(Response::from_string(text)),
                None => req.respond(Response::empty(400)),
            },
        );
    }

    /// 仅替换 tiny_http 的收发边界，供对拍注入暂时无请求、读错与写错。
    #[doc(hidden)]
    pub fn process_with<P: ServerListener, R: ServerListener>(
        providers: &ServerBrokerRoomProviderHandler<P>,
        requests: &ServerBrokerRoomRequestHandler<R>,
        mut receive: impl FnMut() -> io::Result<Option<Request>>,
        mut respond: impl FnMut(Request, Option<String>) -> io::Result<()>,
    ) {
        // 0xe95d7/0xe95eb。首次取请求之前取两个连接表的长度。
        let provider_count = providers.connections.len();
        let request_count = requests.connections.len();
        while let Ok(Some(req)) = receive() {
            // 0xe96b3..0xe96d7 比较完整的 16 字节 URL，包含可能的查询串。
            let body = (req.url() == "/graphwar_status").then(|| {
                let mut text = format!(
                    "room provider handler clients: {provider_count}\nroom request handler clients: {request_count}\n"
                );
                // 0xe980e 每次重新按已报告的系统分组，哈希表迭代顺序不固定。
                for (system, count) in requests.get_clients_systems() {
                    text.push_str(&format!("{system} clients: {count}\n"));
                }
                text
            });
            // 0xe9680..0xe968b。发送失败后仍取下一条请求。
            let _ = respond(req, body);
        }
    }
}
