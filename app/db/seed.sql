-- Fictional customers. Re-running replaces them.
DELETE FROM customers WHERE user_id IN ('cliente1988', 'cliente2001', 'cliente3050', 'cliente4400');

INSERT INTO customers VALUES
('cliente1988', 'Marina Alves', 'Café Porto Alegre', 'active', 'two_business_days', 'Santander', '****4821'),
('cliente2001', 'Rafael Nunes', 'Barbearia Nunes', 'active', 'standard', 'Banco do Brasil', '****0917'),
('cliente3050', 'Lúcia Prado', 'Ateliê Prado', 'under_review', 'thirty_days', 'Get Conta', '****7730'),
('cliente4400', 'Davi Rocha', 'Mercadinho Rocha', 'active', 'same_day', NULL, NULL);

INSERT INTO terminals VALUES
('T-88101', 'cliente1988', 'Get Smart', FALSE, 'wifi', 'none', 64, 'ADQ 1-19', 190),
('T-88102', 'cliente1988', 'Get Clássica', TRUE, '3g', 'good', 91, NULL, 2),
('T-20011', 'cliente2001', 'Get Clássica', TRUE, 'wifi', 'weak', 38, 'ADQ 1-18', 5),
('T-30501', 'cliente3050', 'Get Smart', TRUE, 'wifi', 'good', 77, NULL, 1);

INSERT INTO demo_transactions VALUES
('TX-1001', 'cliente1988', 1, '09:12', 4590, 43, 'debit', 1, 'approved', NULL, NULL),
('TX-1002', 'cliente1988', 1, '12:40', 18900, 595, 'credit', 1, 'approved', NULL, NULL),
('TX-1003', 'cliente1988', 1, '16:05', 60000, 3630, 'credit', 3, 'approved', NULL, NULL),
('TX-1004', 'cliente1988', 1, '18:22', 3200, 0, 'pix', 1, 'approved', NULL, NULL),
('TX-1005', 'cliente1988', 0, '08:47', 25990, 0, 'credit', 1, 'declined', 'ADQ 4-91', 'sale not approved'),
('TX-1006', 'cliente1988', 0, '08:51', 25990, 0, 'credit', 1, 'declined', 'ADQ 4-91', 'sale not approved'),
('TX-1007', 'cliente1988', 4, '11:30', 7800, 246, 'credit', 1, 'approved', NULL, NULL),
('TX-2001', 'cliente2001', 1, '10:00', 5000, 70, 'debit', 1, 'approved', NULL, NULL),
('TX-2002', 'cliente2001', 1, '15:30', 30000, 2394, 'credit', 2, 'approved', NULL, NULL),
('TX-2003', 'cliente2001', 0, '09:15', 4500, 0, 'debit', 1, 'declined', NULL, 'insufficient funds (issuer)'),
('TX-3001', 'cliente3050', 2, '14:00', 120000, 9576, 'credit', 6, 'approved', NULL, NULL),
('TX-4001', 'cliente4400', 1, '21:40', 8900, 280, 'credit', 1, 'approved', NULL, NULL);
