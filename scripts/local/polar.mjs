// A small stand-in for Polar, the payment company, for trying payments on one computer.
// It knows three products, never takes money, and sends signed messages to the API as Polar does.
import { createHmac, randomBytes, randomUUID } from 'node:crypto';
import { createServer } from 'node:http';

export const PRODUCTS = {
  prod_maker: { name: 'Maker', price: 2900, monthly: true },
  prod_team: { name: 'Team', price: 9900, monthly: true },
  prod_extra: { name: 'Extra AI use', price: 1500 },
};
const month = (from, by = 1) => {
  const date = new Date(from);
  date.setUTCMonth(date.getUTCMonth() + by);
  return date.toISOString();
};

export async function startPolar({ port, api }) {
  const token = randomBytes(24).toString('hex'),
    key = randomBytes(24),
    checkouts = new Map(),
    customers = new Map();
  const origin = `http://127.0.0.1:${port}`;
  const customer = (id) => {
    if (!customers.has(id)) customers.set(id, { id, subscriptions: [], orders: [], back: null });
    return customers.get(id);
  };
  const send = async (type, who) => {
    const about = { external_id: who.id };
    const body = JSON.stringify({ type, data: type.startsWith('customer.') ? about : { customer: about } });
    const id = randomUUID(),
      time = String(Math.floor(Date.now() / 1000));
    const mark = createHmac('sha256', key).update(`${id}.${time}.${body}`).digest('base64');
    const answer = await fetch(`${api}/api/payments/webhook`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'webhook-id': id,
        'webhook-timestamp': time,
        'webhook-signature': `v1,${mark}`,
      },
      body,
    });
    if (!answer.ok) console.log(`[polar] ${type} was refused (${answer.status})`);
  };
  const order = (who, product) => {
    const amount = PRODUCTS[product].price;
    who.orders.push({ id: randomUUID(), product_id: product, status: 'paid', paid: true, net_amount: amount, refunded_amount: 0 });
  };
  const pay = async (who, product) => {
    order(who, product);
    if (PRODUCTS[product].monthly) {
      const now = new Date().toISOString();
      who.subscriptions.push({ id: randomUUID(), product_id: product, status: 'active', cancel_at_period_end: false, current_period_start: now, current_period_end: month(now) });
    }
    await send('order.paid', who);
  };
  const live = (who) => who.subscriptions.find((s) => s.status !== 'canceled');
  const ACTIONS = {
    cancel: (who) => (live(who).cancel_at_period_end = true),
    continue: (who) => (live(who).cancel_at_period_end = false),
    change: (who) => (live(who).product_id = live(who).product_id === 'prod_team' ? 'prod_maker' : 'prod_team'),
    fail: (who) => (live(who).status = 'past_due'),
    repair: (who) => (live(who).status = 'active'),
    end: (who) => (live(who).status = 'canceled'),
    month: (who) => {
      const s = live(who);
      [s.current_period_start, s.current_period_end] = [s.current_period_end, month(s.current_period_end)];
      order(who, s.product_id);
    },
    refund: (who) => {
      const last = who.orders.findLast((o) => o.status === 'paid');
      Object.assign(last, { status: 'refunded', refunded_amount: last.net_amount });
    },
  };
  const page = (title, inside) =>
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${title}</title>
     <body style="font:16px system-ui;max-width:34rem;margin:4rem auto;padding:0 1rem"><h1>${title}</h1><p>This page stands in for the payment company. No money moves.</p>${inside}`;

  const server = createServer(async (request, response) => {
    const url = new URL(request.url, origin);
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const text = Buffer.concat(chunks).toString();
    const json = (status, value) => response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(value));
    const html = (value) => response.writeHead(200, { 'Content-Type': 'text/html' }).end(value);
    const go = (where) => response.writeHead(303, { Location: where }).end();
    try {
      if (url.pathname.startsWith('/v1/')) {
        if (request.headers.authorization !== `Bearer ${token}` || !request.headers['polar-version'])
          return json(401, { error: 'unauthorized' });
        const who = customer(url.searchParams.get('external_customer_id') ?? '');
        if (request.method === 'GET') {
          const items = { '/v1/subscriptions/': who.subscriptions, '/v1/orders/': who.orders }[url.pathname];
          return json(200, { items, pagination: { total_count: items.length, max_page: 1 } });
        }
        const data = JSON.parse(text);
        if (url.pathname === '/v1/checkouts/') {
          if (!PRODUCTS[data.products[0]]) return json(422, { error: 'unknown product' });
          const id = randomUUID();
          checkouts.set(id, data);
          return json(201, { id, url: `${origin}/pay/${id}` });
        }
        if (url.pathname === '/v1/customer-sessions/') {
          const known = customers.get(data.external_customer_id);
          if (!known) return json(422, { error: 'unknown customer' });
          known.back = data.return_url;
          return json(201, { customer_portal_url: `${origin}/customer/${known.id}` });
        }
      }
      const [, kind, id] = url.pathname.split('/');
      if (kind === 'pay' && checkouts.has(id)) {
        const data = checkouts.get(id),
          product = PRODUCTS[data.products[0]];
        if (request.method === 'GET')
          return html(page(`${product.name}, $${product.price / 100}`, '<form method="post"><button>Pay</button></form>'));
        await pay(customer(data.external_customer_id), data.products[0]);
        return go(data.success_url);
      }
      if (kind === 'customer' && customers.has(id)) {
        const who = customer(id);
        if (request.method === 'POST') {
          ACTIONS[new URLSearchParams(text).get('do')](who);
          await send('customer.state_changed', who);
          return go(url.pathname);
        }
        return html(page('Your subscription', `<pre>${JSON.stringify(live(who) ?? 'none', null, 2)}</pre><form method="post">${Object.keys(ACTIONS)
          .map((a) => `<button name="do" value="${a}">${a}</button> `).join('')}</form><p><a href="${who.back}">Back to the app</a></p>`));
      }
      json(404, { error: 'not found' });
    } catch (error) {
      json(400, { error: error.message });
    }
  });
  await new Promise((resolve, reject) => server.once('error', reject).listen(port, '127.0.0.1', resolve));
  return {
    env: { POLAR_SERVER: `${origin}/v1`, POLAR_ACCESS_TOKEN: token, POLAR_WEBHOOK_SECRET: `whsec_${key.toString('base64')}` },
    close: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}
