-- SAMPLE DEVICES. Run in Supabase SQL Editor AFTER schema_patch.sql. Safe to run twice.
-- Edit brand/model/specs to match your real devices. Specs are separated by " | ".
INSERT INTO public.equipment (asset_tag, equipment_type, brand, model, specifications, condition, status) VALUES
('LAP-001','Laptop','Dell','Latitude 3420','14" HD display | Intel Core i5 | 8 GB RAM | 256 GB SSD | Windows 11 Pro | Includes charger and carry sleeve','Good','Available'),
('LAP-002','Laptop','Dell','Inspiron 15 3520','15.6" Full HD | Intel Core i5 | 8 GB RAM | 512 GB SSD | Windows 11 | Includes charger','Good','Available'),
('LAP-003','Laptop','Lenovo','ThinkPad E14','14" Full HD | Intel Core i5 | 16 GB RAM | 512 GB SSD | Windows 11 Pro | Good for coding and design','New','Available'),
('LAP-004','Laptop','Lenovo','IdeaPad Slim 3','15.6" Full HD | AMD Ryzen 5 | 8 GB RAM | 512 GB SSD | Windows 11 | Lightweight, long battery life','Good','Available'),
('LAP-005','Laptop','HP','ProBook 440 G9','14" Full HD | Intel Core i5 | 8 GB RAM | 256 GB SSD | Windows 11 Pro | Includes charger','Good','Available'),
('LAP-006','Laptop','HP','250 G9','15.6" HD | Intel Core i3 | 8 GB RAM | 256 GB SSD | Windows 11 | Best for documents and research','Fair','Maintenance'),
('LAP-007','Laptop','Acer','Aspire 5','15.6" Full HD | Intel Core i5 | 8 GB RAM | 512 GB SSD | Windows 11 | Includes charger','Good','Available'),
('LAP-008','Laptop','ASUS','VivoBook 15','15.6" Full HD | AMD Ryzen 5 | 16 GB RAM | 512 GB SSD | Windows 11 | Good for multitasking','New','Available'),
('LAP-009','Laptop','Apple','MacBook Air 13"','13.3" Retina | Apple M1 chip | 8 GB RAM | 256 GB SSD | macOS | Includes USB-C charger','Good','Available'),
('TAB-001','Tablet','Apple','iPad 9th Gen','10.2" display | 64 GB storage | Wi-Fi | Includes case and charger','Good','Available'),
('PRJ-001','Projector','Epson','EB-X06','XGA 1024x768 | 3600 lumens | HDMI and VGA input | Includes remote and HDMI cable','Good','Available')
ON CONFLICT (asset_tag) DO NOTHING;
