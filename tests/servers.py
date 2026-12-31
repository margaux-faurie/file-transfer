"""Private magic-wormhole servers for the tests, so that they need no internet."""

from twisted.application.service import IService
from twisted.internet import endpoints, protocol, reactor
from wormhole_mailbox_server.database import create_or_upgrade_channel_db
from wormhole_mailbox_server.server import make_server
from wormhole_mailbox_server.web import make_web_server
from wormhole_transit_relay import transit_server
from wormhole_transit_relay.usage import create_usage_tracker


def listen(factory) -> int:
    endpoint = endpoints.TCP4ServerEndpoint(reactor, 0, interface="127.0.0.1")
    return endpoint.listen(factory).result.getHost().port


mailbox = make_server(create_or_upgrade_channel_db(":memory:"))
IService(mailbox).startService()

relay = protocol.ServerFactory()
relay.protocol = transit_server.TransitConnection
relay.log_requests = False
relay.transit = transit_server.Transit(
    create_usage_tracker(blur_usage=None, log_file=None, usage_db=None), reactor.seconds
)

print(listen(make_web_server(mailbox, False, [])), listen(relay), flush=True)
reactor.run()
