type CheckoutData = { payment_url?: string; payment_reference?: string; payment_gateway?: string };

const firstChekoutHosts = new Set([
  'paymentcheckoutui.azurewebsites.net',
  'www.firstchekoutdev.com', 'firstchekoutdev.com',
  'www.firstchekout.com', 'firstchekout.com',
]);
const checkoutKey = 'firstchekout_checkout';
export const paymentReferenceKey = 'payment_reference';

function trustedCheckoutUrl(value: string, gateway: string): URL {
  const url = new URL(value);
  const validHost = gateway === 'firstchekout'
    ? firstChekoutHosts.has(url.hostname)
    : gateway === 'paystack' && url.hostname === 'checkout.paystack.com';
  if (url.protocol !== 'https:' || !validHost || url.username || url.password || url.port || url.hash) {
    throw new Error('Invalid payment checkout address.');
  }
  return url;
}

export function getFirstChekoutLink(reference: string | null): string | null {
  if (!reference) return null;
  try {
    const stored = JSON.parse(sessionStorage.getItem(checkoutKey) || 'null');
    if (stored?.reference !== reference || typeof stored?.url !== 'string') return null;
    return trustedCheckoutUrl(stored.url, 'firstchekout').toString();
  } catch {
    return null;
  }
}

export function clearPaymentReference(reference: string) {
  if (localStorage.getItem(paymentReferenceKey) === reference) localStorage.removeItem(paymentReferenceKey);
  if (localStorage.getItem('paystack_reference') === reference) localStorage.removeItem('paystack_reference');
  if (getFirstChekoutLink(reference)) sessionStorage.removeItem(checkoutKey);
}

export async function startPaymentCheckout(data: CheckoutData, onError: (message: string) => void) {
  try {
    if (!data?.payment_url || !data.payment_reference) throw new Error('The payment link was not returned.');
    const gateway = data.payment_gateway || 'paystack'; // Compatibility with older deployments.
    const url = trustedCheckoutUrl(data.payment_url, gateway);
    localStorage.setItem(paymentReferenceKey, data.payment_reference);
    if (gateway === 'firstchekout') {
      // Keep the verification page available even if the bank's hosted page does not return here.
      sessionStorage.setItem(checkoutKey, JSON.stringify({ reference: data.payment_reference, url: url.toString() }));
      window.location.assign('/payment?' + new URLSearchParams({ reference: data.payment_reference, checkout: 'firstchekout' }));
    } else {
      window.location.assign(url.toString());
    }
  } catch (error) {
    onError(error instanceof Error ? error.message : 'Unable to open checkout.');
  }
}
