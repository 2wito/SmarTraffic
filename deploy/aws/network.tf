# There is no NAT gateway, which would cost more than the database. The servers have public
# addresses to download images, but accept no connection from outside.

data "aws_availability_zones" "available" {
  state = "available"

  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

data "http" "my_address" {
  count = var.admin_cidr == null ? 1 : 0
  url   = "https://checkip.amazonaws.com"
}

locals {
  name       = "smart-traffic"
  zones      = slice(data.aws_availability_zones.available.names, 0, 2)
  admin_cidr = coalesce(var.admin_cidr, try("${chomp(data.http.my_address[0].response_body)}/32", null))
}

resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = local.name }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = { Name = local.name }
}

resource "aws_subnet" "servers" {
  count = 2

  vpc_id                  = aws_vpc.main.id
  availability_zone       = local.zones[count.index]
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 4, count.index)
  map_public_ip_on_launch = true

  tags = { Name = "${local.name}-servers-${count.index}" }
}

resource "aws_route_table" "servers" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = { Name = "${local.name}-servers" }
}

resource "aws_route_table_association" "servers" {
  count = 2

  subnet_id      = aws_subnet.servers[count.index].id
  route_table_id = aws_route_table.servers.id
}

# Uses the main route table of the network, which leads nowhere outside.
resource "aws_subnet" "database" {
  count = 2

  vpc_id            = aws_vpc.main.id
  availability_zone = local.zones[count.index]
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, 200 + count.index)

  tags = { Name = "${local.name}-database-${count.index}" }
}
