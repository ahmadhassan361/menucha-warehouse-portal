import api from '@/lib/api';

export const ordersService = {
  async getReadyToPack() {
    const response = await api.get('/orders/ready-to-pack');
    return response.data;
  },

  /**
   * One window of packed/shipped orders. There are over twelve thousand, so
   * this is paged - pass offset to fetch the next window.
   */
  async getPackedOrders(params?: {
    from_date?: string; to_date?: string; search?: string;
    ship_state?: string; limit?: number; offset?: number;
  }): Promise<{
    results: any[]; total: number; offset: number; limit: number; has_more: boolean;
  }> {
    const response = await api.get('/orders/packed', { params });
    return response.data;
  },

  async getOrderDetail(orderId: number) {
    const response = await api.get(`/orders/${orderId}`);
    return response.data;
  },

  async markPacked(orderId: number, notes?: string) {
    const response = await api.post(`/orders/${orderId}/mark-packed`, { notes });
    return response.data;
  },

  async revertToPicking(orderId: number) {
    const response = await api.post(`/orders/${orderId}/revert-to-picking`);
    return response.data;
  },

  /**
   * Close an order that has already gone out. Sends no email to the customer -
   * an order that shipped days ago should not trigger "your order is on its way".
   */
  async markShipped(orderId: number, tracking?: { tracking_number?: string; carrier?: string }) {
    const response = await api.post(`/orders/${orderId}/mark-shipped`, tracking || {});
    return response.data;
  },

  /** Flag one order line as a special/made-to-order item by hand */
  async markItemSpecial(itemId: number, body?: {
    kind?: string; instructions?: string; flag_product?: boolean;
  }) {
    const response = await api.post(`/order-items/${itemId}/mark-special`, body || {});
    return response.data;
  },

  async changeOrderState(orderId: number, state: 'open' | 'ready_to_pack' | 'packed') {
    const response = await api.post(`/orders/${orderId}/change-state`, { state });
    return response.data;
  },
};
