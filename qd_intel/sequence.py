"""Small optional offline sequence challengers, one CPU thread, no model downloads."""


def predict(name, x, y, test):
    import torch
    from torch import nn
    torch.set_num_threads(1)
    torch.manual_seed(17)
    # Only the eight chronological return features, after the bias column.
    def seq(a):
        return torch.tensor(a[:,1:9,None],dtype=torch.float32)
    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.embed = nn.Linear(1,8)
            self.order = nn.Parameter(torch.randn(1,8,8)*.02)
            self.layer = (nn.LSTM(8,8,batch_first=True) if name=="lstm"
                          else nn.TransformerEncoderLayer(8,2,16,dropout=.1,batch_first=True))
            self.head = nn.Linear(8,3)

        def forward(self, a):
            h = self.layer(self.embed(a)+self.order)
            return self.head((h[0] if name=="lstm" else h)[:,-1])
    net = Net()
    optim = torch.optim.Adam(net.parameters(),lr=.01)
    inputs = seq(x)
    labels = torch.tensor(y,dtype=torch.long)
    for _ in range(10):
        optim.zero_grad()
        loss = nn.functional.cross_entropy(net(inputs),labels)
        loss.backward()
        optim.step()
    net.eval()
    with torch.no_grad():
        return net(seq(test)).softmax(1).numpy()
