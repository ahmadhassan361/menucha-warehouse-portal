import api from '@/lib/api';

export interface StockHistoryEntry {
  at: string;
  action: string;
  action_label: string;
  qty: number | null;
  detail: string;
  user: string;
}

export interface StockExceptionHistory {
  exception_id: number;
  sku: string;
  product_title: string;
  qty_short: number;
  qty_received: number;
  qty_outstanding: number;
  history: StockHistoryEntry[];
}

export const stockService = {
  async getExceptions(filters?: { resolved?: boolean; from_date?: string; to_date?: string }) {
    const response = await api.get('/out-of-stock', { params: filters });
    return response.data;
  },

  async exportCSV(filters?: {
    from_date?: string;
    to_date?: string;
    status_filter?: string;
    min_days_old?: number;
    search?: string;
  }) {
    const response = await api.get('/out-of-stock/export', { params: filters, responseType: 'blob' });
    const url = window.URL.createObjectURL(new Blob([response.data]));
    const link = document.createElement('a');
    link.href = url;
    link.setAttribute('download', `stock_exceptions_${new Date().toISOString().split('T')[0]}.csv`);
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(url);
  },

  async sendNotification(channel: 'email' | 'sms', recipients?: string[], message?: string) {
    const response = await api.post('/out-of-stock/send', { channel, recipients, message });
    return response.data;
  },

  /**
   * Record stock arriving back. Pass qtyReceived for a partial delivery -
   * omitting it records the whole shortage as received.
   */
  async resolveException(exceptionId: number, qtyReceived?: number) {
    const response = await api.post(
      `/out-of-stock/${exceptionId}/resolve`,
      qtyReceived != null ? { qty_received: qtyReceived } : {},
    );
    return response.data;
  },

  /** Write a shortage off as no longer needed (removes it from the list) */
  async dismissException(exceptionId: number, reason?: string) {
    const response = await api.post(`/out-of-stock/${exceptionId}/dismiss`, { reason });
    return response.data;
  },

  async reopenException(exceptionId: number) {
    const response = await api.post(`/out-of-stock/${exceptionId}/reopen`);
    return response.data;
  },

  async getHistory(exceptionId: number): Promise<StockExceptionHistory> {
    const response = await api.get(`/out-of-stock/${exceptionId}/history`);
    return response.data;
  },

  async toggleOrderedFromCompany(exceptionId: number) {
    const response = await api.post(`/out-of-stock/${exceptionId}/toggle-ordered`);
    return response.data;
  },

  async toggleNaCancel(exceptionId: number) {
    const response = await api.post(`/out-of-stock/${exceptionId}/toggle-na-cancel`);
    return response.data;
  },
};
