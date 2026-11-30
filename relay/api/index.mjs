import {createRelay} from '../lib/relay.mjs';

// Web-standard Request keeps the raw body stream available for bounded reads.
// No environment secrets, persistence, retries, SDKs or application logging.
export default {fetch: createRelay({upstreamOrigin: process.env.STACKCHAN_CONTROL_ORIGIN})};
