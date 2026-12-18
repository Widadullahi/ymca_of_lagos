import React, { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../context/NewAuthContext';
import { clearPaymentReference, getFirstChekoutLink, paymentReferenceKey } from '../api/paymentCheckout';

// Define types for our transaction data and API response
type ApiResponse = {
  status: boolean;
  message: string;
};

const TransactionValidation: React.FC = () => {
    const { fetchWithAuth, fetchUserProfile, user } = useAuth();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [loading, setLoading] = useState<boolean>(true);
  const [validationResult, setValidationResult] = useState<ApiResponse | null>(null);
  const [manualReference, setManualReference] = useState<string>('');
  const [currentReference, setCurrentReference] = useState<string | null>(null);
  const [isProcessing, setIsProcessing] = useState<boolean>(false);
  const lastAutoVerifiedReference = useRef<string | null>(null);
  const checkoutLink = getFirstChekoutLink(searchParams.get('reference') || localStorage.getItem(paymentReferenceKey));

  const validateTransaction = async (referenceToValidate: string) => {
    setLoading(true);
    setIsProcessing(false);
    setValidationResult(null);
    setCurrentReference(referenceToValidate);
    try {
      const response = await fetchWithAuth({
          method: 'POST',
          path: '/payment/verify',
          body: { reference: referenceToValidate },
          isAthenticated: false
      });
      const successful = response?.status === true && response?.data?.success === true;
      setValidationResult({ status: successful, message: response?.message || 'Unable to verify payment' });
      if (user && successful) {
        fetchUserProfile();
      }
      // Clear payment reference from localStorage after verification if successful
      if (successful) {
        clearPaymentReference(referenceToValidate);
      }
      setLoading(false);
    } catch (error: any) {
      console.error('Error validating transaction:', error);
      console.error('Error details:', JSON.stringify(error, null, 2));
      
      if (error.message === 'Payment still processing') {
        setIsProcessing(true);
        setValidationResult({
          status: false,
          message: 'Your payment is still processing. Please check again in a few moments.'
        });
      } else {
        setValidationResult({
          status: false,
          message: error.message || 'An error occurred while validating the transaction'
        });
      }
      setLoading(false);
    }
  };

  useEffect(() => {
    // First try to get payment reference from localStorage
    const storedReference = localStorage.getItem(paymentReferenceKey) || localStorage.getItem('paystack_reference');
    // Also check URL params for payment reference
    const urlReference = searchParams.get('reference') || searchParams.get('trxref');
    
    if (storedReference || urlReference) {
      const referenceToUse = urlReference || storedReference;
      if (lastAutoVerifiedReference.current === referenceToUse) return;
      lastAutoVerifiedReference.current = referenceToUse;
      setCurrentReference(referenceToUse);
      if (getFirstChekoutLink(referenceToUse)) {
        setLoading(false);
        return;
      }
      validateTransaction(referenceToUse!);
    } else {
      // No payment reference found, show manual input
      setLoading(false);
    }
  }, [searchParams, user, fetchWithAuth, fetchUserProfile]);

  const handleManualVerify = async () => {
    if (!manualReference.trim()) {
      return;
    }
    validateTransaction(manualReference.trim());
  };

  const handleRetry = () => {
    if (currentReference) {
      validateTransaction(currentReference);
    }
  };

  const handleNavigateHome = () => {
    navigate('/');
  };

  const handleNavigateToDashboard = () => {
    navigate('/dashboard');
  };

  // FirstChekOut hosted checkout stays in a separate tab, leaving this reference available.
  if (!loading && !validationResult && checkoutLink && currentReference) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-gray-50 p-4">
        <div className="w-full max-w-md p-8 space-y-5 bg-white rounded-lg shadow-md text-center">
          <h2 className="text-xl font-semibold text-gray-700">Complete your payment</h2>
          <p className="text-gray-500">Open FirstChekOut in a new tab to pay securely. Return here afterwards to confirm your payment.</p>
          <a href={checkoutLink} target="_blank" rel="noopener noreferrer" className="block w-full px-4 py-3 font-medium text-white bg-blue-600 rounded-md hover:bg-blue-700">Open FirstChekOut checkout</a>
          <button onClick={handleRetry} className="w-full px-4 py-2 font-medium text-gray-700 border border-gray-300 rounded-md hover:bg-gray-100">Verify payment</button>
          <p className="text-sm text-gray-500 break-all">YMCA reference: {currentReference}</p>
        </div>
      </div>
    );
  }

  // Loading state
  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-gray-50">
        <div className="w-full max-w-md p-8 space-y-6 bg-white rounded-lg shadow-md">
          <div className="text-center">
            <div className="w-16 h-16 mx-auto border-4 border-gray-200 border-t-blue-500 rounded-full animate-spin"></div>
            <h2 className="mt-4 text-xl font-semibold text-gray-700">Validating transaction...</h2>
            <p className="mt-2 text-gray-500">Please wait while we verify your payment.</p>
          </div>
        </div>
      </div>
    );
  }

  // If we have a validation result, show it
  if (validationResult) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-gray-50">
        <div className="w-full max-w-md p-8 space-y-6 bg-white rounded-lg shadow-md">
          <div className="text-center">
            {validationResult?.status ? (
              <>
                <div className="flex items-center justify-center w-16 h-16 mx-auto bg-green-100 rounded-full">
                  <svg className="w-8 h-8 text-green-500" fill="currentColor" viewBox="0 0 20 20">
                    <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clipRule="evenodd" />
                  </svg>
                </div>
                <h2 className="mt-4 text-xl font-semibold text-gray-700">Payment Successful!</h2>
                <p className="mt-2 text-gray-500">Your transaction has been validated.</p>
                <button 
                  onClick={user ? handleNavigateToDashboard : handleNavigateHome} 
                  className="w-full px-4 py-2 mt-6 font-medium text-white bg-blue-500 rounded-md hover:bg-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2"
                >
                  {user ? "Go to Dashboard" : "Return to Home"}
                </button>
              </>
            ) : (
              <>
                {isProcessing ? (
                  <>
                    <div className="flex items-center justify-center w-16 h-16 mx-auto bg-yellow-100 rounded-full">
                      <svg className="w-8 h-8 text-yellow-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <circle cx="12" cy="12" r="10" strokeWidth="2" strokeDasharray="31.4" strokeDashoffset="15.7" />
                        <line x1="12" y1="8" x2="12" y2="12" strokeWidth="2" />
                        <line x1="12" y1="16" x2="12" y2="16" strokeWidth="2" />
                      </svg>
                    </div>
                    <h2 className="mt-4 text-xl font-semibold text-gray-700">Payment Processing</h2>
                    <p className="mt-2 text-gray-500">{validationResult?.message}</p>
                    <div className="flex flex-col gap-3 mt-6">
                      <button 
                        onClick={handleRetry} 
                        className="w-full px-4 py-2 font-medium text-white bg-yellow-500 rounded-md hover:bg-yellow-600 focus:outline-none focus:ring-2 focus:ring-yellow-500 focus:ring-offset-2"
                      >
                        Check Again
                      </button>
                      <button 
                        onClick={user ? handleNavigateToDashboard : handleNavigateHome} 
                        className="w-full px-4 py-2 font-medium text-gray-700 border border-gray-300 rounded-md hover:bg-gray-100"
                      >
                        {user ? "Return to Dashboard" : "Return to Home"}
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="flex items-center justify-center w-16 h-16 mx-auto bg-red-100 rounded-full">
                      <svg className="w-8 h-8 text-red-500" fill="currentColor" viewBox="0 0 20 20">
                        <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z" clipRule="evenodd" />
                      </svg>
                    </div>
                    <h2 className="mt-4 text-xl font-semibold text-gray-700">Payment Not Confirmed</h2>
                    <p className="mt-2 text-gray-500">{validationResult?.message || 'Your payment has not been confirmed.'}</p>
                    {currentReference && (
                      <button onClick={handleRetry} className="w-full px-4 py-2 mt-6 font-medium text-white bg-blue-600 rounded-md">Check Again</button>
                    )}
                    <button 
                      onClick={user ? handleNavigateToDashboard : handleNavigateHome} 
                      className="w-full px-4 py-2 mt-6 font-medium text-white bg-blue-500 rounded-md hover:bg-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2"
                    >
                      {user ? "Return to Dashboard" : "Return to Home"}
                    </button>
                  </>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    );
  }

  // If no payment reference found, show manual input form
  return (
    <div className="flex flex-col items-center justify-center min-h-screen bg-gray-50">
      <div className="w-full max-w-md p-8 space-y-6 bg-white rounded-lg shadow-md">
        <div className="text-center">
          <h2 className="text-xl font-semibold text-gray-700">Verify Payment</h2>
          <p className="mt-2 text-gray-500">Enter your YMCA payment reference to verify your payment.</p>
        </div>
        <div>
          <input
            type="text"
            placeholder="Enter payment reference"
            value={manualReference}
            onChange={(e) => setManualReference(e.target.value)}
            className="w-full px-4 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2"
          />
        </div>
        <button
          onClick={handleManualVerify}
          className="w-full px-4 py-2 font-medium text-white bg-blue-500 rounded-md hover:bg-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2"
        >
          Verify Payment
        </button>
        <button
          onClick={user ? handleNavigateToDashboard : handleNavigateHome}
          className="w-full px-4 py-2 font-medium text-gray-700 border border-gray-300 rounded-md hover:bg-gray-100"
        >
          {user ? "Return to Dashboard" : "Return to Home"}
        </button>
      </div>
    </div>
  );
};

export default TransactionValidation;
